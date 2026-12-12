// GPL-2.0-or-later. Copyright (C) 2026 Gramps developers.
// Native portable launcher. No installation or shared configuration changes.
using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Web.Script.Serialization;
using System.Windows.Forms;

internal static class GrampsDesktop {
    [DllImport("kernel32", CharSet=CharSet.Unicode)]
    private static extern bool SetDllDirectory(string path);
    [DllImport("libpython3.14.dll", CallingConvention=CallingConvention.Cdecl, CharSet=CharSet.Unicode)]
    private static extern void Py_SetPath(string path);
    [DllImport("libpython3.14.dll", CallingConvention=CallingConvention.Cdecl)]
    private static extern void Py_Initialize();
    [DllImport("libpython3.14.dll", CallingConvention=CallingConvention.Cdecl)]
    private static extern int PyRun_SimpleString([MarshalAs(UnmanagedType.LPUTF8Str)] string code);
    [DllImport("libpython3.14.dll", CallingConvention=CallingConvention.Cdecl)]
    private static extern int Py_FinalizeEx();

    [STAThread]
    private static int Main(string[] args) {
        string root = AppDomain.CurrentDomain.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar);
        string runtime = Path.Combine(root, "runtime");
        string profile = Path.Combine(root, "profile");
        try {
            Directory.CreateDirectory(profile);
            Directory.SetCurrentDirectory(root);
            Environment.SetEnvironmentVariable("GRAMPS_PORTABLE_ROOT", root);
            Environment.SetEnvironmentVariable("GRAMPS_PORTABLE_ARGUMENTS", new JavaScriptSerializer().Serialize(args));
            Environment.SetEnvironmentVariable("GRAMPSHOME", profile);
            Environment.SetEnvironmentVariable("PYTHONDONTWRITEBYTECODE", "1");
            Environment.SetEnvironmentVariable("USERPROFILE", profile);
            Environment.SetEnvironmentVariable("APPDATA", Path.Combine(profile, "AppData", "Roaming"));
            Environment.SetEnvironmentVariable("LOCALAPPDATA", Path.Combine(profile, "AppData", "Local"));
            Environment.SetEnvironmentVariable("GRAMPS_RESOURCES", Path.Combine(root, "share"));
            Environment.SetEnvironmentVariable("GI_TYPELIB_PATH", Path.Combine(runtime, "lib", "girepository-1.0"));
            Environment.SetEnvironmentVariable("GSETTINGS_SCHEMA_DIR", Path.Combine(root, "share", "glib-2.0", "schemas"));
            Environment.SetEnvironmentVariable("GTK_DATA_PREFIX", root);
            Environment.SetEnvironmentVariable("XDG_DATA_DIRS", Path.Combine(root, "share"));
            Environment.SetEnvironmentVariable("PATH", runtime + ";" + Path.Combine(runtime, "lib") + ";" + Environment.GetEnvironmentVariable("PATH"));
            SetDllDirectory(runtime);
            Py_SetPath(Path.Combine(root, "app") + ";" + Path.Combine(runtime, "stdlib") + ";" + Path.Combine(runtime, "lib", "library.zip") + ";" + Path.Combine(runtime, "lib") + ";" + runtime);
            Py_Initialize();
            int result = PyRun_SimpleString(File.ReadAllText(Path.Combine(root, "launch.py")));
            int cleanup = Py_FinalizeEx();
            if (result != 0 || cleanup != 0) {
                MessageBox.Show("Gramps stopped with an error. Details are in profile\\desktop.log.", "Gramps", MessageBoxButtons.OK, MessageBoxIcon.Error);
            }
            return result == 0 && cleanup == 0 ? 0 : 1;
        } catch (Exception error) {
            File.WriteAllText(Path.Combine(profile, "launcher-error.txt"), error.ToString());
            MessageBox.Show("Gramps could not start. Details are in profile\\launcher-error.txt and profile\\desktop.log.", "Gramps", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}
