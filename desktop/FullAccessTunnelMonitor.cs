using System;
using System.Net;

namespace OpenComputerUseDesktop
{
    internal enum FullAccessTunnelState
    {
        Unconfigured,
        Checking,
        Reconnecting,
        Disconnected,
        Connected
    }

    internal sealed class FullAccessTunnelProbeResult
    {
        internal FullAccessTunnelProbeResult(FullAccessTunnelState state, string address)
        {
            State = state;
            Address = address;
        }

        internal FullAccessTunnelState State { get; private set; }
        internal string Address { get; private set; }
    }

    /// <summary>
    /// Checks the configured shared HTTPS MCP entry without sending a credential.
    /// A Bearer challenge confirms that the request reached the selected local mode.
    /// </summary>
    internal sealed class FullAccessTunnelMonitor
    {
        internal FullAccessTunnelProbeResult Probe(string publicUrl)
        {
            Uri endpoint;
            if (!TryGetEndpoint(publicUrl, out endpoint))
                return new FullAccessTunnelProbeResult(FullAccessTunnelState.Unconfigured, null);

            try
            {
                var direct = ProbeOnce(endpoint, null);
                if (direct.State == FullAccessTunnelState.Connected)
                    return direct;
                var proxy = UpdateManager.ResolveWebProxy(endpoint);
                if (proxy != null)
                {
                    var viaProxy = ProbeOnce(endpoint, proxy);
                    if (viaProxy.State == FullAccessTunnelState.Connected)
                        return viaProxy;
                }
            }
            catch (Exception)
            {
                // Network/configuration failures are represented as a disconnected entry.
            }

            return new FullAccessTunnelProbeResult(FullAccessTunnelState.Disconnected, null);
        }

        private static FullAccessTunnelProbeResult ProbeOnce(Uri endpoint, IWebProxy proxy)
        {
            var request = (HttpWebRequest)WebRequest.Create(endpoint);
            request.Method = "GET";
            request.Timeout = 3000;
            request.ReadWriteTimeout = 3000;
            request.KeepAlive = false;
            request.AllowAutoRedirect = false;
            request.Proxy = proxy;
            request.UserAgent = "OpenComputerUse-Shared-Entry-Check";

            HttpWebResponse response = null;
            try
            {
                response = (HttpWebResponse)request.GetResponse();
            }
            catch (WebException error)
            {
                response = error.Response as HttpWebResponse;
            }

            if (response == null)
                return new FullAccessTunnelProbeResult(FullAccessTunnelState.Disconnected, null);

            using (response)
            {
                var challenge = response.Headers["WWW-Authenticate"];
                if (response.StatusCode == HttpStatusCode.Unauthorized &&
                    !String.IsNullOrEmpty(challenge) &&
                    challenge.IndexOf("Bearer", StringComparison.OrdinalIgnoreCase) >= 0)
                    return new FullAccessTunnelProbeResult(FullAccessTunnelState.Connected,
                        endpoint.AbsoluteUri);
            }
            return new FullAccessTunnelProbeResult(FullAccessTunnelState.Disconnected, null);
        }

        private static bool TryGetEndpoint(string publicUrl, out Uri endpoint)
        {
            endpoint = null;
            Uri parsed;
            if (String.IsNullOrEmpty(publicUrl) || !Uri.TryCreate(publicUrl, UriKind.Absolute, out parsed) ||
                parsed.Scheme != Uri.UriSchemeHttps || parsed.UserInfo.Length != 0 ||
                parsed.AbsolutePath.Length <= 1 || !parsed.AbsolutePath.EndsWith("/mcp", StringComparison.Ordinal) ||
                !String.IsNullOrEmpty(parsed.Query) || !String.IsNullOrEmpty(parsed.Fragment))
                return false;
            endpoint = parsed;
            return true;
        }
    }
}
