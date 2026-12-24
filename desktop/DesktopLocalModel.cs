namespace OpenComputerUseDesktop
{
    internal sealed partial class DesktopView
    {
        partial void OpenLocalModelConnectionSettings()
        {
            new LocalModelConnectionWindow(window, AgentPlannerCapability.FromExistingDetection(detectedAgents), runtime.Root).ShowDialog();
        }
    }
}
