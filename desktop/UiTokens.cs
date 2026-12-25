using System;
using System.Windows;
using System.Windows.Media;

namespace OpenComputerUseDesktop
{
    internal static class UiTokens
    {
        public static Brush Raw(string hex)
        {
            return (Brush)new BrushConverter().ConvertFromString(hex);
        }

        public static Brush Get(string key, string fallbackHex)
        {
            try
            {
                Brush found = Lookup(key);
                if (found != null) return found;
                if (!key.StartsWith("Ds", StringComparison.Ordinal))
                {
                    found = Lookup("Ds" + key);
                    if (found != null) return found;
                }
            }
            catch { }
            return Raw(fallbackHex);
        }

        private static Brush Lookup(string resourceKey)
        {
            var app = Application.Current;
            if (app == null) return null;
            var win = app.MainWindow;
            if (win != null)
            {
                var v = win.TryFindResource(resourceKey) as Brush;
                if (v != null) return v;
            }
            return app.TryFindResource(resourceKey) as Brush;
        }
    }
}
