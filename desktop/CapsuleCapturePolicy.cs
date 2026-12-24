using System;

namespace OpenComputerUseDesktop
{
    // Only the UI owner may change this policy. Workers may validate concurrently.
    // An unexpected system value or failed write/readback latches permanently.
    internal sealed class CapsuleCapturePolicy
    {
        internal const uint Visible = 0;
        internal const uint Protected = 0x11;
        private readonly object sync = new object();
        private bool initialized, failed;
        private uint expected;

        internal bool Validate(Func<uint?> read)
        {
            lock(sync)
            {
                if(failed || !initialized) return false;
                try { if(read() == expected) return true; } catch { }
                failed=true;
                return false;
            }
        }

        internal bool Apply(bool protect, Func<uint?> read, Func<uint, bool> write)
        {
            lock(sync)
            {
                if(failed) return false;
                uint next=protect ? Protected : Visible;
                try
                {
                    // A deliberate transition cannot be used to launder a pre-existing mismatch.
                    if(initialized && read()!=expected) { failed=true; return false; }
                    if((!initialized || expected!=next) && !write(next)) { failed=true; return false; }
                    if(read()!=next) { failed=true; return false; }
                    expected=next; initialized=true;
                    return true;
                }
                catch { failed=true; return false; }
            }
        }
    }
}
