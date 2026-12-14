// GPL-2.0-or-later. Copyright (C) 2026 Gramps developers.
// Native portable launcher. No installation or shared configuration changes.
using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Web.Script.Serialization;
using System.Windows.Forms;

internal static class GrampsDesktop {
    [DllImport("kernel32", CharSet=CharSet.Unicode, SetLastError=true)]
    private static extern bool SetDllDirectory(string path);
    [DllImport("libpython3.14.dll", CallingConvention=CallingConvention.Cdecl)]
    private static extern IntPtr PyInitConfig_Create();
    [DllImport("libpython3.14.dll", CallingConvention=CallingConvention.Cdecl)]
    private static extern void PyInitConfig_Free(IntPtr config);
    [DllImport("libpython3.14.dll", CallingConvention=CallingConvention.Cdecl)]
    private static extern int PyInitConfig_SetInt(IntPtr config, string option, long value);
    [DllImport("libpython3.14.dll", CallingConvention=CallingConvention.Cdecl)]
    private static extern int PyInitConfig_SetStrList(IntPtr config, string option, UIntPtr length, [In] IntPtr[] items);
    [DllImport("libpython3.14.dll", CallingConvention=CallingConvention.Cdecl)]
    private static extern int PyInitConfig_GetError(IntPtr config, out IntPtr message);
    [DllImport("libpython3.14.dll", CallingConvention=CallingConvention.Cdecl)]
    private static extern int Py_InitializeFromInitConfig(IntPtr config);
    [DllImport("libpython3.14.dll", CallingConvention=CallingConvention.Cdecl)]
    private static extern int PyRun_SimpleString([MarshalAs(UnmanagedType.LPUTF8Str)] string code);
    [DllImport("libpython3.14.dll", CallingConvention=CallingConvention.Cdecl)]
    private static extern int Py_FinalizeEx();

    private static void CheckConfig(IntPtr config, int result) {
        if (result == 0) return;
        IntPtr message;
        PyInitConfig_GetError(config, out message);
        if (message == IntPtr.Zero) throw new InvalidOperationException("Python initialisation failed.");
        int length = 0;
        while (Marshal.ReadByte(message, length) != 0) length++;
        byte[] bytes = new byte[length];
        Marshal.Copy(message, bytes, 0, length);
        throw new InvalidOperationException(Encoding.UTF8.GetString(bytes));
    }

    private static void InitialisePython(string root, string runtime) {
        string[] paths = {
            Path.Combine(root, "app"), Path.Combine(runtime, "stdlib"),
            Path.Combine(runtime, "lib", "library.zip"), Path.Combine(runtime, "lib"), runtime
        };
        IntPtr[] items = new IntPtr[paths.Length];
        IntPtr config = PyInitConfig_Create();
        if (config == IntPtr.Zero) throw new OutOfMemoryException();
        try {
            for (int index = 0; index < paths.Length; index++) {
                byte[] bytes = Encoding.UTF8.GetBytes(paths[index] + "\0");
                items[index] = Marshal.AllocHGlobal(bytes.Length);
                Marshal.Copy(bytes, 0, items[index], bytes.Length);
            }
            CheckConfig(config, PyInitConfig_SetInt(config, "write_bytecode", 0));
            CheckConfig(config, PyInitConfig_SetInt(config, "site_import", 0));
            CheckConfig(config, PyInitConfig_SetStrList(config, "module_search_paths", (UIntPtr)items.Length, items));
            CheckConfig(config, PyInitConfig_SetInt(config, "module_search_paths_set", 1));
            CheckConfig(config, Py_InitializeFromInitConfig(config));
        } finally {
            PyInitConfig_Free(config);
            foreach (IntPtr item in items) Marshal.FreeHGlobal(item);
        }
    }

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
            Environment.SetEnvironmentVariable("HOME", profile);
            Environment.SetEnvironmentVariable("XDG_CACHE_HOME", Path.Combine(profile, "cache"));
            Environment.SetEnvironmentVariable("USERPROFILE", profile);
            Environment.SetEnvironmentVariable("APPDATA", Path.Combine(profile, "AppData", "Roaming"));
            Environment.SetEnvironmentVariable("LOCALAPPDATA", Path.Combine(profile, "AppData", "Local"));
            Environment.SetEnvironmentVariable("GRAMPS_RESOURCES", Path.Combine(root, "share"));
            Environment.SetEnvironmentVariable("GI_TYPELIB_PATH", Path.Combine(runtime, "lib", "girepository-1.0"));
            Environment.SetEnvironmentVariable("GSETTINGS_SCHEMA_DIR", Path.Combine(root, "share", "glib-2.0", "schemas"));
            Environment.SetEnvironmentVariable("GTK_DATA_PREFIX", root);
            Environment.SetEnvironmentVariable("XDG_DATA_DIRS", Path.Combine(root, "share"));
            Environment.SetEnvironmentVariable("PATH", runtime + ";" + Path.Combine(runtime, "lib") + ";" + Environment.GetEnvironmentVariable("PATH"));
            string script = File.ReadAllText(Path.Combine(root, "launch.py"));
            if (!SetDllDirectory(runtime)) throw new System.ComponentModel.Win32Exception();
            InitialisePython(root, runtime);
            int result, cleanup;
            try {
                result = PyRun_SimpleString(script);
            } finally {
                cleanup = Py_FinalizeEx();
            }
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
