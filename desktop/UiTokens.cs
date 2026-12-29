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

        public static Brush TryGet(string key)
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
            return null;
        }

        public static Color Color(string key, string fallbackHex)
        {
            var sb = TryGet(key) as SolidColorBrush;
            if (sb != null) return sb.Color;
            return (Color)ColorConverter.ConvertFromString(fallbackHex);
        }

        internal static CornerRadius CardRadius
        {
            get
            {
                var app = Application.Current;
                var value = app == null ? null : app.TryFindResource("CardRadius");
                return value is CornerRadius ? (CornerRadius)value : new CornerRadius(20);
            }
        }

        internal static Thickness CardPadding
        {
            get
            {
                var app = Application.Current;
                var value = app == null ? null : app.TryFindResource("CardPadding");
                return value is Thickness ? (Thickness)value : new Thickness(24, 22, 24, 22);
            }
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
