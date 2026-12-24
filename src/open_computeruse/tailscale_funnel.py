"""Tailscale Funnel preflight checks and foreground Job-Object process manager."""

from __future__ import annotations

from contextlib import suppress
from dataclasses import asdict, dataclass
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
from threading import RLock
from typing import Any, Callable

from .platform_compat import (
    ProcessTreeManager,
    is_macos,
    is_windows,
    subprocess_creation_kwargs,
    terminate_process_tree,
)
from .worker_job import WorkerJob
from .tunnel_network import inherited_proxy_env


_logger = logging.getLogger(__name__)

TAILSCALE_DOWNLOAD_URL = "https://tailscale.com/download"
TAILSCALE_LOGIN_GUIDE_URL = "https://tailscale.com/kb/1017/install"
TAILSCALE_FUNNEL_GUIDE_URL = "https://tailscale.com/kb/1223/funnel"
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MACOS_TAILSCALE_CANDIDATES = (
    "/Applications/Tailscale.app/Contents/MacOS/Tailscale",
    "/opt/homebrew/bin/tailscale",
)


def resolve_tailscale_cli(
    *,
    which: Callable[[str], str | None] = shutil.which,
    path_exists: Callable[[str], bool] | None = None,
) -> str | None:
    cli = which("tailscale")
    if cli:
        return cli
    if is_windows() and path_exists is None:
        for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
            if base:
                candidate = Path(base) / "Tailscale" / "tailscale.exe"
                if candidate.is_file():
                    return str(candidate)
    if is_macos():
        checker = path_exists or (lambda candidate: Path(candidate).is_file())
        for candidate in MACOS_TAILSCALE_CANDIDATES:
            if checker(candidate):
                return candidate
    return None


@dataclass(frozen=True)
class TailscalePreflightResult:
    ok: bool
    code: str
    detail: str
    dns_name: str | None = None
    public_base_url: str | None = None
    mcp_url: str | None = None
    guide_url: str = TAILSCALE_FUNNEL_GUIDE_URL

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _normalize_dns_name(raw: Any) -> str:
    if not isinstance(raw, str):
        return ""
    return raw.strip().rstrip(".").lower()


def _has_funnel_capability(self_node: dict[str, Any]) -> bool:
    caps = self_node.get("Capabilities")
    if isinstance(caps, list):
        lowered = [str(item).lower() for item in caps]
        has_funnel = any("funnel" in item for item in lowered)
        has_https = any("https" in item or "funnel" in item for item in lowered)
        return has_funnel and has_https
    cap_map = self_node.get("CapMap")
    if isinstance(cap_map, dict):
        lowered_keys = [str(k).lower() for k in cap_map.keys()]
        return any("funnel" in k for k in lowered_keys)
    return False


def preflight_tailscale_funnel(
    *,
    which: Callable[[str], str | None] = shutil.which,
    path_exists: Callable[[str], bool] | None = None,
    runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    timeout: float = 5.0,
) -> TailscalePreflightResult:
    cli_path = resolve_tailscale_cli(which=which, path_exists=path_exists)
    if not cli_path:
        return TailscalePreflightResult(
            ok=False,
            code="TAILSCALE_NOT_INSTALLED",
            detail="Tailscale CLI was not found in PATH.",
            guide_url=TAILSCALE_DOWNLOAD_URL,
        )

    try:
        proc = runner(
            [cli_path, "status", "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=inherited_proxy_env(),
            shell=False,
            creationflags=_CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except FileNotFoundError:
        return TailscalePreflightResult(
            ok=False,
            code="TAILSCALE_NOT_INSTALLED",
            detail="Tailscale CLI executable could not be launched.",
            guide_url=TAILSCALE_DOWNLOAD_URL,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return TailscalePreflightResult(
            ok=False,
            code="TAILSCALE_NOT_LOGGED_IN",
            detail=f"Unable to query Tailscale status: {exc}",
            guide_url=TAILSCALE_LOGIN_GUIDE_URL,
        )

    if proc.returncode != 0:
        return TailscalePreflightResult(
            ok=False,
            code="TAILSCALE_NOT_LOGGED_IN",
            detail=(proc.stderr or proc.stdout or "tailscale status --json failed").strip(),
            guide_url=TAILSCALE_LOGIN_GUIDE_URL,
        )

    try:
        payload = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError:
        return TailscalePreflightResult(
            ok=False,
            code="TAILSCALE_NOT_LOGGED_IN",
            detail="Invalid JSON from tailscale status --json.",
            guide_url=TAILSCALE_LOGIN_GUIDE_URL,
        )

    if not isinstance(payload, dict) or payload.get("BackendState") != "Running":
        return TailscalePreflightResult(
            ok=False,
            code="TAILSCALE_NOT_LOGGED_IN",
            detail=f"Tailscale BackendState is {payload.get('BackendState')!r}.",
            guide_url=TAILSCALE_LOGIN_GUIDE_URL,
        )

    self_node = payload.get("Self")
    dns_name = _normalize_dns_name(self_node.get("DNSName") if isinstance(self_node, dict) else "")
    if not dns_name or not dns_name.endswith(".ts.net"):
        return TailscalePreflightResult(
            ok=False,
            code="TAILSCALE_NOT_LOGGED_IN",
            detail="Tailscale Self.DNSName is unavailable or not a .ts.net MagicDNS name.",
            guide_url=TAILSCALE_LOGIN_GUIDE_URL,
        )

    if not isinstance(self_node, dict) or not _has_funnel_capability(self_node):
        return TailscalePreflightResult(
            ok=False,
            code="TAILSCALE_FUNNEL_DISABLED",
            detail="Tailscale node does not have HTTPS and Funnel capabilities enabled.",
            dns_name=dns_name,
            guide_url=TAILSCALE_FUNNEL_GUIDE_URL,
        )

    public_base_url = f"https://{dns_name}"
    return TailscalePreflightResult(
        ok=True,
        code="READY",
        detail="Tailscale Funnel is ready.",
        dns_name=dns_name,
        public_base_url=public_base_url,
        mcp_url=f"{public_base_url}/mcp",
        guide_url=TAILSCALE_FUNNEL_GUIDE_URL,
    )


class TailscaleFunnelManager:
    """Host foreground `tailscale funnel` inside a kill-on-close Windows Job Object."""

    def __init__(
        self,
        *,
        which: Callable[[str], str | None] = shutil.which,
        runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
        popen_factory: Callable[..., Any] = subprocess.Popen,
        job_factory: Callable[[], WorkerJob] = WorkerJob,
    ) -> None:
        self._lock = RLock()
        self._which = which
        self._runner = runner
        self._popen_factory = popen_factory
        self._job_factory = job_factory
        self._process: Any = None
        self._job: WorkerJob | None = None
        self._public_base_url: str | None = None
        self._local_port: int | None = None
        self._https_port: int = 443

    def preflight(self) -> TailscalePreflightResult:
        return preflight_tailscale_funnel(which=self._which, runner=self._runner)

    def can_start_automatic(self) -> bool:
        """An automatic mode must not claim port 443 from unmanaged Serve/Funnel."""
        cli = resolve_tailscale_cli(which=self._which)
        if not cli:
            return False
        try:
            check = self._runner([cli, "funnel", "status", "--json"],
                capture_output=True, text=True, timeout=5.0, shell=False,
                **({"creationflags": _CREATE_NO_WINDOW} if is_windows() else {}))
            if check.returncode != 0:
                return False
            status = json.loads(check.stdout)
            # Unknown nonempty configuration is treated as busy; never reset it.
            if status is None or status == {}:
                return True
            return isinstance(status, dict) and all(k in {"TCP", "Web", "AllowFunnel", "Services", "Foreground"} and not v for k, v in status.items())
        except (OSError, subprocess.SubprocessError, ValueError, TypeError):
            return False

    def start(
        self,
        local_port: int,
        *,
        https_port: int = 443,
        public_base_url: str | None = None,
        on_public_url: Callable[[str | None], None] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            self._stop_locked()
            resolved_url = public_base_url
            if resolved_url is None:
                check = self.preflight()
                if not check.ok or not check.public_base_url:
                    raise RuntimeError(f"{check.code}: {check.detail}")
                resolved_url = check.public_base_url

            cli_path = resolve_tailscale_cli(which=self._which) or "tailscale"
            argv = [cli_path, "funnel"]
            if int(https_port) != 443:
                argv.append(f"--https={int(https_port)}")
            argv.append(f"http://127.0.0.1:{int(local_port)}")
            kwargs: dict[str, Any] = {
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL,
                "shell": False,
                "env": inherited_proxy_env(),
                **subprocess_creation_kwargs(),
            }
            proc = self._popen_factory(argv, **kwargs)
            job: Any = None
            try:
                tree = ProcessTreeManager(job_factory=self._job_factory)
                job = tree.attach(proc)
            except Exception:
                with suppress(Exception):
                    proc.terminate()
                if job is not None:
                    with suppress(Exception):
                        job.close()
                raise

            if proc.poll() is not None:
                with suppress(Exception):
                    job.close()
                raise RuntimeError(f"tailscale funnel exited prematurely with code {proc.returncode}")

            self._process = proc
            self._job = job
            self._public_base_url = resolved_url
            self._local_port = int(local_port)
            self._https_port = int(https_port)

        if on_public_url is not None:
            on_public_url(resolved_url)
        return self.status()

    def stop(self, *, on_public_url: Callable[[str | None], None] | None = None) -> dict[str, Any]:
        with self._lock:
            self._stop_locked()
            snap = self.status()
        if on_public_url is not None:
            with suppress(Exception):
                on_public_url(None)
        return snap

    def _stop_locked(self) -> None:
        proc = self._process
        job = self._job
        https_port = self._https_port or 443
        had_process = proc is not None
        self._process = None
        self._job = None
        self._public_base_url = None
        self._local_port = None

        terminate_process_tree(
            getattr(proc, "pid", None),
            proc=proc,
            job=job,
            runner=self._runner,
            timeout_s=2.0,
        )

        if had_process:
            cli_path = resolve_tailscale_cli(which=self._which)
            if cli_path:
                with suppress(OSError, subprocess.SubprocessError):
                    self._runner(
                        [cli_path, "funnel", f"--https={int(https_port)}", "off"],
                        capture_output=True,
                        text=True,
                        timeout=3.0,
                        shell=False,
                        **({"creationflags": _CREATE_NO_WINDOW} if is_windows() else {}),
                    )

    def status(self) -> dict[str, Any]:
        with self._lock:
            proc = self._process
            running = bool(proc is not None and proc.poll() is None)
            pid = getattr(proc, "pid", None) if running else None
            public_url = self._public_base_url if running else None
            mcp_url = f"{public_url}/mcp" if public_url else None
            return {
                "running": running,
                "pid": pid,
                "public_url": public_url,
                "mcp_url": mcp_url,
                "local_port": self._local_port if running else None,
            }
