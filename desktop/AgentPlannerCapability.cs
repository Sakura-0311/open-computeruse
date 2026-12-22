using System;
using System.Collections.Generic;

namespace OpenComputerUseDesktop
{
    // Detection only, not authorization or a launch adapter. CanRunDirect
    // means a safely isolated, automatically selectable provider, not the separate
    // opt-in experimental native Codex route (which has explicit residual risk).
    internal sealed class AgentPlannerCapability
    {
        internal string Name { get; private set; }
        internal LocalAgentKind Kind { get; private set; }
        internal string StatusKey { get; private set; }
        internal bool CanRunDirect { get { return false; } }
        internal bool SupportsNativeAudio { get { return false; } }
        internal bool CanGuidePairing { get; private set; }
        internal static List<AgentPlannerCapability> FromExistingDetection(IEnumerable<LocalAgentDescriptor> agents)
        {
            var result = new List<AgentPlannerCapability>();
            if (agents == null) return result;
            foreach (var agent in agents)
            {
                if (agent == null || String.IsNullOrWhiteSpace(agent.DisplayName)) continue;
                string status = agent.State == LocalAgentConfigState.Connected ? "agent.state_connected"
                    : agent.State == LocalAgentConfigState.ConfiguredUnverified ? "agent.state_configured"
                    : "agent.state_disconnected";
                result.Add(new AgentPlannerCapability { Name = agent.DisplayName, Kind = agent.Kind, StatusKey = status, CanGuidePairing = agent.State == LocalAgentConfigState.Connected || agent.State == LocalAgentConfigState.ConfiguredUnverified });
            }
            // Never select the first detected supplier or silently fall back to a different one.
            return result;
        }
    }
}
