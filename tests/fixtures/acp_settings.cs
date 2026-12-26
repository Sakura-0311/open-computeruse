namespace OpenComputerUseDesktop
{
    // Isolated executable, no access to production planner settings.
    internal sealed class PlannerSettings
    {
        internal bool IsAcp = true, Pixels = false;
        internal string AcpKind = "antigravity", AcpExecutable = null, AcpSha = null, AcpNodeExecutable = null, AcpNodeSha = null;
        internal static bool SameRoute(PlannerSettings a, PlannerSettings b)
        { return a.AcpExecutable == b.AcpExecutable && a.AcpSha == b.AcpSha && a.Pixels == b.Pixels; }
        internal static bool AcpEffectiveAllowed(PlannerSettings route) { return true; }
    }

}
