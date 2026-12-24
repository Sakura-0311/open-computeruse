using System;

namespace OpenComputerUseDesktop
{
    // All calls are serialized by the WPF dispatcher. Selecting a new view (even
    // the same model) invalidates asynchronous replies from the old view.
    internal sealed class VoiceModelStatusView
    {
        private string model;
        internal long Generation { get; private set; }

        internal long Select(string selectedModel)
        {
            model = selectedModel;
            return ++Generation;
        }

        internal bool IsCurrent(long generation, string selectedModel)
        {
            return model != null && generation == Generation &&
                String.Equals(model, selectedModel, StringComparison.Ordinal);
        }
    }
}
