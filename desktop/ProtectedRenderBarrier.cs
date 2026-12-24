using System;
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Media;
using System.Windows.Threading;

namespace OpenComputerUseDesktop
{
    internal static class ProtectedRenderBarrier
    {
        [DllImport("dwmapi.dll")] private static extern int DwmFlush();

        // The cleared surface is still WDA_EXCLUDEFROMCAPTURE and shown only
        // under that protection. Wait for a fresh WPF rendering callback and
        // drain its dispatcher work, then flush DWM before allowing capture.
        // Bounds the render wait and fails closed if no frame can be observed.
        internal static bool Wait(Window window)
        {
            window.Dispatcher.VerifyAccess();
            if(!window.IsVisible)return false;
            var frame=new DispatcherFrame();
            bool posted=false,rendered=false,timedOut=false;
            EventHandler render=null;
            var timer=new DispatcherTimer(DispatcherPriority.Send,window.Dispatcher){Interval=TimeSpan.FromMilliseconds(700)};
            timer.Tick+=delegate{timedOut=true;frame.Continue=false;};
            render=delegate{
                if(posted)return;posted=true;
                window.Dispatcher.BeginInvoke(DispatcherPriority.ContextIdle,new Action(delegate{
                    if(!timedOut){rendered=true;frame.Continue=false;}
                }));
            };
            CompositionTarget.Rendering+=render;
            try
            {
                timer.Start();
                window.InvalidateVisual();window.UpdateLayout();
                Dispatcher.PushFrame(frame);
                return rendered && !timedOut && window.IsVisible && DwmFlush()==0;
            }
            catch{return false;}
            finally{timer.Stop();CompositionTarget.Rendering-=render;}
        }
    }
}
