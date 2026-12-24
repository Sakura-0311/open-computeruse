using System;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Windows.Forms;

[assembly: AssemblyProduct("Desktop Test Fixture")]
[assembly: AssemblyDescription("Single step test window")]
[assembly: AssemblyVersion("1.0.0.0")]

class StepFixture : Form
{
    private readonly Button add = new Button { Text = "Increment", Bounds = new Rectangle(45, 40, 190, 55) };
    private readonly Button other = new Button { Text = "Other", Bounds = new Rectangle(265, 40, 180, 55) };
    private readonly Label count = new Label { Text = "0", Bounds = new Rectangle(465, 40, 170, 60) };
    private int value;
    private readonly string directory;

    private StepFixture(string dir)
    {
        directory = dir;
        Text = "OCU single step test";
        ClientSize = new Size(710, 360);
        StartPosition = FormStartPosition.CenterScreen;
        BackColor = Color.White;
        count.Font = new Font("Segoe UI", 22);
        Controls.AddRange(new Control[] { add, other, count });
        add.Click += delegate {
            count.Text = (++value).ToString();
            Record("increment");
        };
        MouseDown += delegate { Record("down"); };
        MouseUp += delegate { Record("up"); };
        MouseMove += delegate(object sender, MouseEventArgs args) {
            if (args.Button == MouseButtons.Left) Record("drag");
        };
        var prompt = new Label { Bounds = new Rectangle(15, 12, 680, 126), Font = new Font("Microsoft YaHei UI", 16),
                                 TextAlign = ContentAlignment.MiddleCenter, Visible = false };
        if (File.Exists(Path.Combine(directory, "human"))) {
            Controls.Add(prompt);
            prompt.BringToFront();
            prompt.Visible = true;
            KeyPreview = true;
            KeyDown += delegate { Record("key"); };
            MouseWheel += delegate { Record("wheel"); };
            prompt.Text = "接管测试 · 请将鼠标移到下方白色区域，等待绿色提示";
        }
        Shown += delegate {
            Activate();
            add.Focus();
            File.WriteAllText(Path.Combine(dir, "hwnd"), Handle.ToInt64().ToString());
        };
        var timer = new Timer { Interval = 40 };
        timer.Tick += delegate {
            var path = Path.Combine(dir, "command");
            if (!File.Exists(path)) return;
            try {
                string command = File.ReadAllText(path);
                File.Delete(path);
                if (command.StartsWith("show:") || command.StartsWith("wait:")) {
                    prompt.Text = command.Substring(5);
                    prompt.ForeColor = command.StartsWith("show:") ? Color.White : Color.Black;
                    prompt.BackColor = command.StartsWith("show:") ? Color.SeaGreen : Color.AliceBlue;
                }
                if (command == "focus") other.Focus();
                if (command == "resize") Width += 10;
                if (command == "sensitive") other.Text = "Send";
                if (command == "normal") other.Text = "Other";
                if (command == "away") {
                    using (var pop = new Form { Text = "Second test window", Width = 300, Height = 160 }) {
                        var dismiss = new Timer { Interval = 320 };
                        dismiss.Tick += delegate { dismiss.Stop(); pop.Close(); };
                        dismiss.Start();
                        pop.ShowDialog(this);
                        dismiss.Dispose();
                    }
                }
                if (command == "close") Close();
            } catch (IOException) { }
        };
        timer.Start();
    }

    private void Record(string item)
    {
        File.AppendAllText(Path.Combine(directory, "events"), DateTime.UtcNow.Ticks + " " + item + "\n");
    }

    [STAThread]
    static void Main(string[] args)
    {
        Application.EnableVisualStyles();
        Application.Run(new StepFixture(args[0]));
    }
}
