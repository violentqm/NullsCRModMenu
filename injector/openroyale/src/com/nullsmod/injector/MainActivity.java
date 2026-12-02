package com.nullsmod.injector;

import android.app.Activity;
import android.content.Context;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.InputType;
import android.view.Gravity;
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
import java.util.zip.ZipEntry;
import java.util.zip.ZipFile;

/**
 * Root menu injector for several Clash Royale mods, selectable at runtime.
 *
 * Mechanism (unchanged from the original Nulls injector): with root it replaces
 * the target app's libscid_sdk.so with a shim that side-loads the menu
 * (clashserverlua.so), keeping the real library as .orig. libg.so has
 * DT_NEEDED libscid_sdk.so, so the shim loads on next launch.
 *
 * What is now dynamic: a Profile carries the ABI, the menu + shim binaries, and
 * a default package, so one build handles OpenROYALE (arm32) and two Nulls
 * versions (arm64); the Custom profile uses the OpenROYALE menu with a
 * user-typed package. The package box is always editable, so other packages of
 * the same modded server work too. The libg version/CRC is only logged, never
 * enforced, so any rebuild injects without prompts.
 */
public class MainActivity extends Activity {

    /** A target configuration. All profiles install the menu as clashserverlua.so
     *  and shim libscid_sdk.so; only the binaries, ABI and default package vary. */
    static final class Profile {
        final String name, abi, menuAsset, shimAsset, pkg;
        Profile(String name, String abi, String menuAsset, String shimAsset, String pkg) {
            this.name = name; this.abi = abi; this.menuAsset = menuAsset;
            this.shimAsset = shimAsset; this.pkg = pkg;
        }
    }

    // OpenROYALE is 32-bit (armeabi-v7a -> lib/arm); Nulls is 64-bit (lib/arm64).
    static final Profile OPENROYALE = new Profile(
            "OpenROYALE", "arm", "or_menu.so", "or_shim.so", "OPEN.ROYALE.clashroyale");
    static final Profile NULLS = new Profile(
            "Nulls", "arm64", "nulls_a_menu.so", "nulls_shim.so", "nullsroyale.rel.free");
    static final Profile NULLS2 = new Profile(
            "Nulls v2", "arm64", "nulls_b_menu.so", "nulls_shim.so", "nullsroyale.rel.free");
    // Custom = OpenROYALE menu/ABI, package typed by the user.
    static final Profile CUSTOM = new Profile(
            "Custom", "arm", "or_menu.so", "or_shim.so", "");
    static final Profile[] PROFILES = { OPENROYALE, NULLS, NULLS2, CUSTOM };

    static final String MENU_DEST = "clashserverlua.so";
    static final String SCID = "libscid_sdk.so";

    // palette
    static final int BG = 0xFF0F0F12, CARD = 0xFF17171C, TEXT = 0xFFF2F2F5,
            DIM = 0xFF9A96A5, ACCENT = 0xFF7C5CFF, DANGER = 0xFFFF5C7C;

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
        root.addView(title("Pick a target, check the package, tap Inject (root).", 13, DIM));

        // preset row(s)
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
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                    0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
            lp.setMargins(dp(3), 0, dp(3), 0);
            btn.setLayoutParams(lp);
            btn.setOnClickListener(new View.OnClickListener() {
                @Override public void onClick(View v) { select(p); }
            });
            presetBtns[i] = btn;
            rowPresets.addView(btn);
        }
        root.addView(rowPresets);

        // package box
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

        // action buttons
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
        inject.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) { doInject(); }
        });
        remove.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) { doRemove(); }
        });
        open.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) { openGame(pkg()); }
        });

        // log
        logView = new TextView(this);
        logView.setTextColor(DIM);
        logView.setTextSize(12);
        logView.setPadding(0, dp(14), 0, 0);
        logView.setText("");
        root.addView(logView);

        setContentView(scroll);

        // restore last selection / package
        String lastPkg = prefs.getString("pkg", null);
        int lastProfile = prefs.getInt("profile", 0);
        if (lastProfile < 0 || lastProfile >= PROFILES.length) lastProfile = 0;
        select(PROFILES[lastProfile]);
        if (lastPkg != null) pkgBox.setText(lastPkg);

        checkRoot();
    }

    void select(Profile p) {
        active = p;
        for (int i = 0; i < PROFILES.length; i++) {
            presetBtns[i].setBackgroundColor(PROFILES[i] == p ? ACCENT : CARD);
        }
        // prefill the package (editable); Custom leaves whatever is typed
        if (p != CUSTOM) pkgBox.setText(p.pkg);
        prefs.edit().putInt("profile", indexOf(p)).apply();
        log("Target: " + p.name + " (" + p.abi + ", menu " + p.menuAsset + ")");
    }

    int indexOf(Profile p) {
        for (int i = 0; i < PROFILES.length; i++) if (PROFILES[i] == p) return i;
        return 0;
    }

    String pkg() { return pkgBox.getText().toString().trim(); }

    static boolean validPackage(String s) {
        return s != null && s.matches("[A-Za-z][A-Za-z0-9_]*(\\.[A-Za-z][A-Za-z0-9_]*)+");
    }

    // ---- actions ----

    void doInject() {
        final Profile p = active;
        final String pkg = pkg();
        if (!validPackage(pkg)) { log("\"" + pkg + "\" isn't a valid package name."); return; }
        prefs.edit().putString("pkg", pkg).apply();
        run(new Runnable() { @Override public void run() { inject(p, pkg); } });
    }

    void doRemove() {
        final Profile p = active;
        final String pkg = pkg();
        if (!validPackage(pkg)) { log("\"" + pkg + "\" isn't a valid package name."); return; }
        run(new Runnable() { @Override public void run() { remove(p, pkg); } });
    }

    void inject(Profile p, String pkg) {
        try {
            log("Injecting " + p.name + " into " + pkg + "…");
            String apk = apkPath(pkg);
            if (apk == null) { log(pkg + " is not installed."); return; }

            // version info only (never blocks): log the game's libg CRC
            logLibgCrc(apk, p.abi);

            File menu = stage(p.menuAsset);
            File shim = stage(p.shimAsset);
            String parent = new File(apk).getParent();
            String libDir = parent + "/lib/" + p.abi;

            StringBuilder s = new StringBuilder("set -e\n");
            s.append("mkdir -p ").append(q(libDir)).append('\n');
            // keep a one-time backup of the real companion library
            s.append("if [ -f ").append(q(libDir + "/" + SCID))
             .append(" ] && [ ! -f ").append(q(libDir + "/" + SCID + ".orig"))
             .append(" ]; then cp ").append(q(libDir + "/" + SCID)).append(' ')
             .append(q(libDir + "/" + SCID + ".orig")).append("; fi\n");
            s.append("cp ").append(q(menu.getPath())).append(' ')
             .append(q(libDir + "/" + MENU_DEST)).append('\n');
            s.append("cp ").append(q(shim.getPath())).append(' ')
             .append(q(libDir + "/" + SCID)).append('\n');
            s.append("chown -R system:system ").append(q(parent)).append('\n');
            s.append("chmod 755 ").append(q(parent)).append(' ').append(q(libDir)).append('\n');
            s.append("chmod 644 ").append(q(libDir + "/" + MENU_DEST)).append(' ')
             .append(q(libDir + "/" + SCID)).append('\n');
            s.append("chcon -R u:object_r:apk_data_file:s0 ").append(q(parent)).append('\n');
            s.append("am force-stop ").append(pkg).append('\n');
            s.append("echo INJECTED\n");

            Shell r = su(s.toString());
            if (r.out.contains("INJECTED")) log("Done: " + libDir + ". Launch the game.");
            else log("Failed (" + r.out.trim() + " " + r.err.trim() + ").");
        } catch (Exception e) {
            log("Error: " + e);
        }
    }

    void remove(Profile p, String pkg) {
        try {
            log("Removing from " + pkg + "…");
            String apk = apkPath(pkg);
            if (apk == null) { log(pkg + " is not installed."); return; }
            String libDir = new File(apk).getParent() + "/lib/" + p.abi;
            StringBuilder s = new StringBuilder("set -e\n");
            s.append("rm -f ").append(q(libDir + "/" + MENU_DEST)).append('\n');
            s.append("if [ -f ").append(q(libDir + "/" + SCID + ".orig")).append(" ]; then mv -f ")
             .append(q(libDir + "/" + SCID + ".orig")).append(' ').append(q(libDir + "/" + SCID))
             .append("; fi\n");
            s.append("chcon -R u:object_r:apk_data_file:s0 ").append(q(new File(apk).getParent())).append('\n');
            s.append("am force-stop ").append(pkg).append('\n');
            s.append("echo REMOVED\n");
            Shell r = su(s.toString());
            log(r.out.contains("REMOVED") ? "Removed; original restored." : "Failed (" + r.out.trim() + ").");
        } catch (Exception e) {
            log("Error: " + e);
        }
    }

    void openGame(String pkg) {
        if (!validPackage(pkg)) { log("Enter a package first."); return; }
        run(new Runnable() { @Override public void run() {
            su("monkey -p " + pkg + " -c android.intent.category.LAUNCHER 1\n");
            log("Launched " + pkg + " (if installed).");
        }});
    }

    // ---- helpers (ported from the reference injector) ----

    /** `pm path <pkg>` -> the base.apk path, or null if not installed. */
    String apkPath(String pkg) {
        Shell r = su("pm path " + pkg + "\n");
        for (String line : r.out.split("\n")) {
            if (line.startsWith("package:") && line.endsWith("base.apk")) return line.substring(8).trim();
        }
        for (String line : r.out.split("\n")) {
            if (line.startsWith("package:")) return line.substring(8).trim();
        }
        return null;
    }

    /** Log the installed game's libg CRC for reference. Never throws/aborts. */
    void logLibgCrc(String apk, String abi) {
        try (ZipFile z = new ZipFile(apk)) {
            String entry = "lib/" + (abi.equals("arm64") ? "arm64-v8a" : "armeabi-v7a") + "/libg.so";
            ZipEntry e = z.getEntry(entry);
            if (e != null) log("Game libg CRC " + Long.toHexString(e.getCrc()) + " (not enforced).");
        } catch (Exception ignored) { }
    }

    /** Copy an asset to the cache dir and return the staged file. */
    File stage(String name) throws Exception {
        File dir = new File(getCacheDir(), "stage");
        dir.mkdirs();
        File out = new File(dir, name);
        try (InputStream in = getAssets().open(name); OutputStream os = new FileOutputStream(out)) {
            byte[] buf = new byte[1 << 16];
            int n;
            while ((n = in.read(buf)) > 0) os.write(buf, 0, n);
        }
        out.setReadable(true, false);
        return out;
    }

    /** Single-quote a path for the shell. */
    static String q(String s) { return "'" + s.replace("'", "'\\''") + "'"; }

    void checkRoot() {
        run(new Runnable() { @Override public void run() {
            Shell r = su("id\n");
            log(r.out.contains("uid=0") ? "Root OK." : "Root NOT available — grant superuser, then retry.");
        }});
    }

    /** Run one script through `su` and capture stdout/stderr. */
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
        } catch (Exception e) {
            sh.err = String.valueOf(e);
        }
        return sh;
    }

    static String readAll(InputStream in) throws Exception {
        java.io.ByteArrayOutputStream bos = new java.io.ByteArrayOutputStream();
        byte[] b = new byte[4096];
        int n;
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
        b.setAllCaps(false);
        b.setText(label);
        b.setTextColor(TEXT);
        b.setBackgroundColor(color);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        lp.setMargins(dp(3), 0, dp(3), 0);
        b.setLayoutParams(lp);
        return b;
    }

    TextView title(String s, int sp, int color) {
        TextView t = new TextView(this);
        t.setText(s);
        t.setTextColor(color);
        t.setTextSize(sp);
        return t;
    }

    int dp(float v) { return (int) (v * getResources().getDisplayMetrics().density + 0.5f); }
}
