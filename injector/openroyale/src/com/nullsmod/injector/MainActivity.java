package com.nullsmod.injector;

import android.app.Activity;
import android.content.Context;
import android.content.SharedPreferences;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.InputType;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * Root menu injector for several Clash Royale mods, selectable at runtime and
 * ABI-aware (works whether the installed game is 32-bit arm or 64-bit arm64).
 *
 * Mechanism (unchanged from the original Nulls injector): with root it replaces
 * the target app's libscid_sdk.so with a shim that side-loads the menu
 * (clashserverlua.so), keeping the real library as .orig. libg.so has
 * DT_NEEDED libscid_sdk.so, so the shim loads on next launch.
 *
 * Profiles pick which menu to install; the ABI (and the lib/<abi> directory the
 * files go into) is detected from the installed app at inject time. The
 * OpenROYALE/Custom menu ships in both arm and arm64; the two Nulls menus are
 * arm64. The package box is always editable, so other packages of the same
 * modded server work. The libg CRC is logged, never enforced.
 */
public class MainActivity extends Activity {

    // kind: "or" = our overlay (both ABIs), "nulls_a"/"nulls_b" = arm64 Nulls menus
    static final class Profile {
        final String name, kind, pkg;
        Profile(String name, String kind, String pkg) { this.name = name; this.kind = kind; this.pkg = pkg; }
    }

    static final Profile OPENROYALE = new Profile("OpenROYALE", "or", "OPEN.ROYALE.clashroyale");
    static final Profile NULLS  = new Profile("Nulls",    "nulls_a", "nullsroyale.rel.free");
    static final Profile NULLS2 = new Profile("Nulls v2", "nulls_b", "nullsroyale.rel.free");
    static final Profile CUSTOM = new Profile("Custom",   "or",      "");
    static final Profile[] PROFILES = { OPENROYALE, NULLS, NULLS2, CUSTOM };

    static final String MENU_DEST = "clashserverlua.so";
    static final String SCID = "libscid_sdk.so";

    static final int BG = 0xFF0F0F12, CARD = 0xFF17171C, TEXT = 0xFFF2F2F5,
            DIM = 0xFF9A96A5, ACCENT = 0xFF7C5CFF;

    final Handler ui = new Handler(Looper.getMainLooper());
    final ExecutorService worker = Executors.newSingleThreadExecutor();

    SharedPreferences prefs;
    EditText pkgBox;
    TextView logView;
    Button[] presetBtns;
    Profile active = OPENROYALE;

    @Override protected void onCreate(Bundle b) {
        super.onCreate(b);
        prefs = getSharedPreferences("cfg", Context.MODE_PRIVATE);

        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(BG);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        int pad = dp(16);
        root.setPadding(pad, pad, pad, pad);
        scroll.addView(root);

        root.addView(title("Menu Injector", 22, TEXT));
        root.addView(title("Pick a target, check the package, tap Inject (root). ABI auto-detected.", 13, DIM));

        LinearLayout rowPresets = new LinearLayout(this);
        rowPresets.setOrientation(LinearLayout.HORIZONTAL);
        rowPresets.setPadding(0, dp(12), 0, 0);
        presetBtns = new Button[PROFILES.length];
        for (int i = 0; i < PROFILES.length; i++) {
            final Profile p = PROFILES[i];
            Button btn = new Button(this);
            btn.setAllCaps(false);
            btn.setText(p.name);
            btn.setTextColor(TEXT);
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
            lp.setMargins(dp(3), 0, dp(3), 0);
            btn.setLayoutParams(lp);
            btn.setOnClickListener(new View.OnClickListener() {
                @Override public void onClick(View v) { select(p); }
            });
            presetBtns[i] = btn;
            rowPresets.addView(btn);
        }
        root.addView(rowPresets);

        pkgBox = new EditText(this);
        pkgBox.setSingleLine(true);
        pkgBox.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        pkgBox.setTextColor(TEXT);
        pkgBox.setHintTextColor(DIM);
        pkgBox.setHint("package name, e.g. OPEN.ROYALE.clashroyale");
        pkgBox.setBackgroundColor(CARD);
        pkgBox.setPadding(dp(12), dp(12), dp(12), dp(12));
        LinearLayout.LayoutParams boxlp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        boxlp.setMargins(0, dp(12), 0, 0);
        pkgBox.setLayoutParams(boxlp);
        root.addView(pkgBox);

        LinearLayout rowActions = new LinearLayout(this);
        rowActions.setOrientation(LinearLayout.HORIZONTAL);
        rowActions.setPadding(0, dp(12), 0, 0);
        Button inject = action("Inject menu", ACCENT);
        Button remove = action("Remove", CARD);
        Button open = action("Open game", CARD);
        rowActions.addView(inject);
        rowActions.addView(remove);
        rowActions.addView(open);
        root.addView(rowActions);
        inject.setOnClickListener(new View.OnClickListener() { @Override public void onClick(View v) { doInject(); } });
        remove.setOnClickListener(new View.OnClickListener() { @Override public void onClick(View v) { doRemove(); } });
        open.setOnClickListener(new View.OnClickListener() { @Override public void onClick(View v) { openGame(pkg()); } });

        Button crash = action("Get crash log", CARD);
        LinearLayout.LayoutParams clp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        clp.setMargins(0, dp(8), 0, 0);
        crash.setLayoutParams(clp);
        root.addView(crash);
        crash.setOnClickListener(new View.OnClickListener() { @Override public void onClick(View v) { crashLog(); } });

        logView = new TextView(this);
        logView.setTextColor(DIM);
        logView.setTextSize(12);
        logView.setPadding(0, dp(14), 0, 0);
        root.addView(logView);

        setContentView(scroll);

        String lastPkg = prefs.getString("pkg", null);
        int lastProfile = prefs.getInt("profile", 0);
        if (lastProfile < 0 || lastProfile >= PROFILES.length) lastProfile = 0;
        select(PROFILES[lastProfile]);
        if (lastPkg != null) pkgBox.setText(lastPkg);
        checkRoot();
    }

    void select(Profile p) {
        active = p;
        for (int i = 0; i < PROFILES.length; i++)
            presetBtns[i].setBackgroundColor(PROFILES[i] == p ? ACCENT : CARD);
        if (p != CUSTOM) pkgBox.setText(p.pkg);
        prefs.edit().putInt("profile", indexOf(p)).apply();
        log("Target: " + p.name);
    }

    int indexOf(Profile p) { for (int i = 0; i < PROFILES.length; i++) if (PROFILES[i] == p) return i; return 0; }
    String pkg() { return pkgBox.getText().toString().trim(); }

    static boolean validPackage(String s) {
        return s != null && s.matches("[A-Za-z][A-Za-z0-9_]*(\\.[A-Za-z][A-Za-z0-9_]*)+");
    }

    void doInject() {
        final Profile p = active; final String pkg = pkg();
        if (!validPackage(pkg)) { log("\"" + pkg + "\" isn't a valid package name."); return; }
        prefs.edit().putString("pkg", pkg).apply();
        run(new Runnable() { @Override public void run() { inject(p, pkg); } });
    }
    void doRemove() {
        final Profile p = active; final String pkg = pkg();
        if (!validPackage(pkg)) { log("\"" + pkg + "\" isn't a valid package name."); return; }
        run(new Runnable() { @Override public void run() { remove(pkg); } });
    }

    /** menu/shim asset names for a profile at a detected abi ("arm"/"arm64"). */
    String menuAsset(Profile p, String abi) {
        if (p.kind.equals("nulls_a")) return "nulls_a_menu.so";
        if (p.kind.equals("nulls_b")) return "nulls_b_menu.so";
        return "or_menu_" + abi + ".so";
    }
    String shimAsset(Profile p, String abi) {
        if (p.kind.startsWith("nulls")) return "nulls_shim.so";
        return "or_shim_" + abi + ".so";
    }

    // OpenROYALE/Custom have anti-tamper that rejects a modified libscid_sdk.so,
    // so they use runtime ptrace injection (no file change). Nulls has no such
    // check, so it uses the companion-shim file swap.
    void inject(Profile p, String pkg) {
        if (p.kind.equals("or")) runtimeInject(p, pkg);
        else injectFileSwap(p, pkg);
    }

    /** Attach to the already-running game and load the overlay into it, without
     *  modifying any existing lib (libscid_sdk.so is untouched). */
    void runtimeInject(Profile p, String pkg) {
        try {
            String apk = apkPath(pkg);
            if (apk == null) { log(pkg + " is not installed."); return; }
            Shell pr = su("pidof " + pkg + "\n");
            String pid = pr.out.trim().isEmpty() ? "" : pr.out.trim().split("\\s+")[0];
            if (pid.isEmpty()) { log("Launch " + pkg + " first — runtime inject attaches to the live game."); return; }
            String parent = new File(apk).getParent();
            String abi = detectAbi(parent, pkg);
            String libDir = parent + "/lib/" + abi;
            String dst = libDir + "/" + MENU_DEST;
            log("Runtime-injecting into " + pkg + " (pid " + pid + ", " + abi + ")…");
            File menu = stage(menuAsset(p, abi));      // or_menu_<abi>.so
            File inj = stage("inject_" + abi);         // ptrace injector binary
            StringBuilder s = new StringBuilder();
            s.append("echo \"id: $(id 2>/dev/null)\"\n");
            // allow ptrace: EPERM on PTRACE_ATTACH even as root comes from yama
            // ptrace_scope and/or SELinux. Open every gate we can, then restore.
            s.append("echo 0 > /proc/sys/kernel/yama/ptrace_scope 2>/dev/null; echo \"ptrace_scope now: $(cat /proc/sys/kernel/yama/ptrace_scope 2>/dev/null)\"\n");
            s.append("ENF=$(getenforce 2>/dev/null); setenforce 0 2>/dev/null; echo \"enforce now: $(getenforce 2>/dev/null) (was $ENF)\"\n");
            // if setenforce is blocked, add a live SELinux allow-rule for ptrace
            s.append("for T in su magisk kernelsu shell init; do magiskpolicy --live \"allow $T * process ptrace\" 2>/dev/null; done\n");
            s.append("ksud sepolicy patch \"allow su * process ptrace\" 2>/dev/null\n");
            // overlay in the app's own lib dir (permitted, non-writable load path);
            // libscid_sdk.so is untouched so the integrity check stays clean
            s.append("cp ").append(q(menu.getPath())).append(' ').append(q(dst)).append(" 2>/dev/null\n");
            s.append("chown system:system ").append(q(dst)).append(" 2>/dev/null; chmod 0644 ").append(q(dst)).append(" 2>/dev/null\n");
            s.append("chcon u:object_r:apk_data_file:s0 ").append(q(dst)).append(" 2>/dev/null; restorecon ").append(q(dst)).append(" 2>/dev/null\n");
            s.append("cp ").append(q(inj.getPath())).append(" /data/local/tmp/.oinj 2>/dev/null; chmod 0755 /data/local/tmp/.oinj 2>/dev/null\n");
            s.append("/data/local/tmp/.oinj -p ").append(pid).append(' ').append(q(dst)).append(" 2>&1\n");
            s.append("[ \"$ENF\" = Enforcing ] && setenforce 1 2>/dev/null; true\n");
            s.append("echo '--- overlay log ---'; cat /data/data/").append(pkg).append("/oroyale_overlay.log 2>/dev/null | tail -30\n");
            Shell r = su(s.toString());
            log(r.out.trim());
        } catch (Exception e) { log("Error: " + e); }
    }

    void injectFileSwap(Profile p, String pkg) {
        try {
            log("Injecting " + p.name + " into " + pkg + "…");
            String apk = apkPath(pkg);
            if (apk == null) { log(pkg + " is not installed."); return; }
            String parent = new File(apk).getParent();
            String abi = detectAbi(parent, pkg);       // "arm64" or "arm"
            if (p.kind.startsWith("nulls") && !"arm64".equals(abi))
                log("Note: Nulls menus are arm64 but the app looks " + abi + " — may not load.");
            String libDir = parent + "/lib/" + abi;
            log("ABI " + abi + ", libdir " + libDir);

            File menu = stage(menuAsset(p, abi));
            File shim = stage(shimAsset(p, abi));

            StringBuilder s = new StringBuilder("set -e\n");
            s.append("mkdir -p ").append(q(libDir)).append('\n');
            s.append("if [ -f ").append(q(libDir + "/" + SCID))
             .append(" ] && [ ! -f ").append(q(libDir + "/" + SCID + ".orig"))
             .append(" ]; then cp ").append(q(libDir + "/" + SCID)).append(' ')
             .append(q(libDir + "/" + SCID + ".orig")).append("; fi\n");
            s.append("cp ").append(q(menu.getPath())).append(' ').append(q(libDir + "/" + MENU_DEST)).append('\n');
            s.append("cp ").append(q(shim.getPath())).append(' ').append(q(libDir + "/" + SCID)).append('\n');
            s.append("chown -R system:system ").append(q(parent)).append('\n');
            s.append("chmod 755 ").append(q(parent)).append(' ').append(q(libDir)).append('\n');
            s.append("chmod 644 ").append(q(libDir + "/" + MENU_DEST)).append(' ').append(q(libDir + "/" + SCID)).append('\n');
            s.append("chcon -R u:object_r:apk_data_file:s0 ").append(q(parent)).append('\n');
            s.append("am force-stop ").append(pkg).append('\n');
            s.append("echo INJECTED\n");

            Shell r = su(s.toString());
            if (r.out.contains("INJECTED")) log("Done. Launch the game.");
            else log("Failed (" + r.out.trim() + " " + r.err.trim() + ").");
        } catch (Exception e) { log("Error: " + e); }
    }

    void remove(String pkg) {
        try {
            log("Removing from " + pkg + "…");
            String apk = apkPath(pkg);
            if (apk == null) { log(pkg + " is not installed."); return; }
            String parent = new File(apk).getParent();
            // restore in whichever lib dir we may have touched
            StringBuilder s = new StringBuilder("set -e\n");
            for (String abi : new String[]{"arm64", "arm"}) {
                String d = parent + "/lib/" + abi;
                s.append("if [ -f ").append(q(d + "/" + SCID + ".orig")).append(" ]; then ")
                 .append("rm -f ").append(q(d + "/" + MENU_DEST)).append("; mv -f ")
                 .append(q(d + "/" + SCID + ".orig")).append(' ').append(q(d + "/" + SCID)).append("; fi\n");
            }
            s.append("chcon -R u:object_r:apk_data_file:s0 ").append(q(parent)).append('\n');
            s.append("am force-stop ").append(pkg).append('\n');
            s.append("echo REMOVED\n");
            Shell r = su(s.toString());
            log(r.out.contains("REMOVED") ? "Removed; original restored." : "Failed (" + r.out.trim() + ").");
        } catch (Exception e) { log("Error: " + e); }
    }

    void openGame(String pkg) {
        if (!validPackage(pkg)) { log("Enter a package first."); return; }
        run(new Runnable() { @Override public void run() {
            su("monkey -p " + pkg + " -c android.intent.category.LAUNCHER 1\n");
            log("Launched " + pkg + " (if installed).");
        }});
    }

    /** Collect the native crash (overlay log + crash buffer + newest tombstone)
     *  into /sdcard/Download/OpenRoyaleCrash.txt and show a tail. Run after the
     *  crash — logcat buffers and the tombstone persist. */
    void crashLog() {
        final String pkg = pkg();
        run(new Runnable() { @Override public void run() {
            String out = "/sdcard/Download/OpenRoyaleCrash.txt";
            String P = validPackage(pkg) ? pkg : "";
            StringBuilder s = new StringBuilder();
            s.append("{ echo '== when =='; date;");
            s.append(" echo '== device =='; getprop ro.product.model; getprop ro.build.version.release; getprop ro.product.cpu.abi;");
            s.append(" echo \"== target == ").append(P).append("\";");
            // the overlay/shim's own persistent log (survives logcat rotation)
            s.append(" echo; echo '== overlay file log =='; cat /data/data/").append(P).append("/oroyale_overlay.log 2>/dev/null | tail -n 200;");
            s.append(" echo; echo '== overlay logcat =='; logcat -d -s ORoyaleOverlay 2>/dev/null | tail -n 120;");
            // Java crashes (no tombstone) + native signals
            s.append(" echo; echo '== crash buffer =='; logcat -b crash -d 2>/dev/null | tail -n 300;");
            s.append(" echo; echo '== AndroidRuntime / signals (main) =='; logcat -d 2>/dev/null | grep -aE 'AndroidRuntime|FATAL EXCEPTION|Fatal signal|ORoyaleOverlay|clashserverlua|libscid|beginning of crash' | tail -n 200;");
            // newest tombstone whose text actually names the target package
            s.append(" echo; echo '== matching tombstone =='; for f in $(ls -t /data/tombstones/ 2>/dev/null | grep -v '\\.pb$'); do");
            s.append(" if grep -qa '").append(P).append("' /data/tombstones/$f 2>/dev/null; then echo \"file=$f\"; sed -n '1,140p' /data/tombstones/$f; break; fi; done;");
            s.append(" } 2>&1 | tee ").append(q(out)).append(" >/dev/null; chmod 644 ").append(q(out)).append("; cat ").append(q(out)).append('\n');
            log("Collecting crash log for " + (P.isEmpty() ? "(enter a package!)" : P) + "…");
            Shell r = su(s.toString());
            String o = r.out == null ? "" : r.out;
            log("Saved to " + out + " (" + o.length() + " bytes). Send me that file.");
            log("---- tail ----");
            log(o.length() > 3500 ? o.substring(o.length() - 3500) : o);
        }});
    }

    /** `pm path <pkg>` -> the base.apk path, or null. */
    String apkPath(String pkg) {
        Shell r = su("pm path " + pkg + "\n");
        for (String line : r.out.split("\n"))
            if (line.startsWith("package:") && line.endsWith("base.apk")) return line.substring(8).trim();
        for (String line : r.out.split("\n"))
            if (line.startsWith("package:")) return line.substring(8).trim();
        return null;
    }

    /** Detect the installed app's ABI by which extracted lib dir holds libg.so. */
    String detectAbi(String parent, String pkg) {
        Shell r = su("[ -e " + q(parent + "/lib/arm64/libg.so") + " ] && echo A64; "
                   + "[ -e " + q(parent + "/lib/arm/libg.so") + " ] && echo A32\n");
        if (r.out.contains("A64")) return "arm64";
        if (r.out.contains("A32")) return "arm";
        // fall back to the app's reported primary ABI
        Shell d = su("dumpsys package " + pkg + " 2>/dev/null | grep -m1 primaryCpuAbi\n");
        return d.out.contains("arm64") ? "arm64" : "arm";
    }

    File stage(String name) throws Exception {
        File dir = new File(getCacheDir(), "stage");
        dir.mkdirs();
        File out = new File(dir, name);
        File dl = new File(getFilesDir(), name);
        try (InputStream in = dl.isFile() ? new java.io.FileInputStream(dl) : getAssets().open(name);
             OutputStream os = new FileOutputStream(out)) {
            byte[] buf = new byte[1 << 16]; int n;
            while ((n = in.read(buf)) > 0) os.write(buf, 0, n);
        }
        out.setReadable(true, false);
        return out;
    }

    static String q(String s) { return "'" + s.replace("'", "'\\''") + "'"; }

    void checkRoot() {
        run(new Runnable() { @Override public void run() {
            Shell r = su("id\n");
            log(r.out.contains("uid=0") ? "Root OK." : "Root NOT available — grant superuser, then retry.");
        }});
    }

    Shell su(String script) {
        Shell sh = new Shell();
        try {
            Process p = Runtime.getRuntime().exec(new String[]{"su", "-c", "sh"});
            p.getOutputStream().write(script.getBytes());
            p.getOutputStream().write("\nexit\n".getBytes());
            p.getOutputStream().flush();
            p.getOutputStream().close();
            sh.out = readAll(p.getInputStream());
            sh.err = readAll(p.getErrorStream());
            p.waitFor();
        } catch (Exception e) { sh.err = String.valueOf(e); }
        return sh;
    }

    static String readAll(InputStream in) throws Exception {
        java.io.ByteArrayOutputStream bos = new java.io.ByteArrayOutputStream();
        byte[] b = new byte[4096]; int n;
        while ((n = in.read(b)) > 0) bos.write(b, 0, n);
        return bos.toString();
    }

    static final class Shell { String out = "", err = ""; }

    void run(final Runnable r) { worker.submit(r); }

    void log(final String msg) {
        ui.post(new Runnable() { @Override public void run() {
            logView.setText(logView.getText() + (logView.getText().length() == 0 ? "" : "\n") + msg);
        }});
    }

    Button action(String label, int color) {
        Button b = new Button(this);
        b.setAllCaps(false); b.setText(label); b.setTextColor(TEXT); b.setBackgroundColor(color);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        lp.setMargins(dp(3), 0, dp(3), 0); b.setLayoutParams(lp);
        return b;
    }
    TextView title(String s, int sp, int color) {
        TextView t = new TextView(this); t.setText(s); t.setTextColor(color); t.setTextSize(sp); return t;
    }
    int dp(float v) { return (int) (v * getResources().getDisplayMetrics().density + 0.5f); }
}
