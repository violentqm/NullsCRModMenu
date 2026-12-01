package com.nullsmod.injector;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.io.OutputStreamWriter;
import java.io.Writer;
import java.net.HttpURLConnection;
import java.net.URL;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.zip.ZipEntry;
import java.util.zip.ZipFile;

/**
 * Root injector for the Nulls mod menu.
 *
 * Android looks for an app's native libraries in its install folder
 * (/data/app/.../lib/arm64) before the ones inside its APK. The injector uses
 * root to put the patched menu there:
 *  - nullsroyale.rel.free (normal Nulls Royale): the menu plus the mod's libscid_sdk.so, which
 *    is the normal Nulls Connect library with one extra line that loads the menu.
 *    The original libscid_sdk.so, if the app has one there, is backed up.
 *  - nullsroyale.ai.clashserverlua (the old mod APK): just the menu.
 * Restart the game to load it.
 */
public class MainActivity extends Activity {

    static final class BuildInfo {
        static final String VERSION = "1.4";
    }

    static final String NORMAL_PKG = "nullsroyale.rel.free";
    static final String MOD_PKG = "nullsroyale.ai.clashserverlua";
    /** CRC32 of lib/arm64-v8a/libg.so in the Nulls v16 build the menu was made for. */
    static final long EXPECTED_LIBG_CRC = 0x83a8e87bL;
    static final String RAW =
            "https://raw.githubusercontent.com/violentqm/NullsCRModMenu/ccr-ed098926-7icm4g/patched/lib/arm64-v8a/";
    static final String MENU = "clashserverlua.so";
    static final String SCID = "libscid_sdk.so";

    static final int BG = 0xFF0F1117, CARD = 0xFF181A22, TEXT = 0xFFF0F2F8, DIM = 0xFF8A8FA3;
    static final int ACCENT = 0xFF7C5CFF, ACCENT_DARK = 0xFF2A2440, DANGER = 0xFF3A2230;

    final ExecutorService worker = Executors.newSingleThreadExecutor();
    final Handler ui = new Handler(Looper.getMainLooper());

    String target = NORMAL_PKG;
    TextView logView, rootView;
    Button normalBtn;
    android.widget.EditText customBox;
    boolean customSelected;

    // ---------------------------------------------------------------- UI

    int dp(float v) {
        return (int) TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v, getResources().getDisplayMetrics());
    }

    GradientDrawable rounded(int color, int strokeColor) {
        GradientDrawable g = new GradientDrawable();
        g.setColor(color);
        g.setCornerRadius(dp(14));
        if (strokeColor != 0) g.setStroke(dp(1), strokeColor);
        return g;
    }

    Button button(String text, int color) {
        Button b = new Button(this);
        b.setText(text);
        b.setAllCaps(false);
        b.setTextColor(TEXT);
        b.setTextSize(15);
        b.setTypeface(Typeface.DEFAULT_BOLD);
        b.setBackground(rounded(color, 0));
        b.setStateListAnimator(null);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, dp(50));
        lp.topMargin = dp(10);
        b.setLayoutParams(lp);
        return b;
    }

    TextView label(String text, float size, int color, boolean bold) {
        TextView t = new TextView(this);
        t.setText(text);
        t.setTextSize(size);
        t.setTextColor(color);
        if (bold) t.setTypeface(Typeface.DEFAULT_BOLD);
        return t;
    }

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        getWindow().setStatusBarColor(BG);
        getWindow().setNavigationBarColor(BG);

        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(BG);
        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.setPadding(dp(20), dp(28), dp(20), dp(28));
        scroll.addView(col);

        col.addView(label("Nulls Menu Injector", 24, TEXT, true));
        TextView sub = label("Injects the mod menu into an installed Nulls app (root).", 14, DIM, false);
        sub.setPadding(0, dp(4), 0, dp(14));
        col.addView(sub);

        rootView = label("Checking root…", 13, DIM, false);
        col.addView(rootView);

        TextView t = label("Target app", 13, DIM, true);
        t.setPadding(0, dp(18), 0, 0);
        col.addView(t);
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        normalBtn = button("Nulls Royale\nnullsroyale.rel.free", ACCENT);
        normalBtn.setTextSize(13);
        LinearLayout.LayoutParams nlp = new LinearLayout.LayoutParams(0, dp(64), 1f);
        nlp.topMargin = dp(8);
        normalBtn.setLayoutParams(nlp);

        // second box: type any package name
        customBox = new android.widget.EditText(this);
        customBox.setHint("Type package name");
        customBox.setHintTextColor(DIM);
        customBox.setTextColor(TEXT);
        customBox.setTextSize(13);
        customBox.setSingleLine(true);
        customBox.setGravity(Gravity.CENTER);
        customBox.setInputType(android.text.InputType.TYPE_CLASS_TEXT
                | android.text.InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
                | android.text.InputType.TYPE_TEXT_VARIATION_URI);
        customBox.setPadding(dp(10), 0, dp(10), 0);
        LinearLayout.LayoutParams clp = new LinearLayout.LayoutParams(0, dp(64), 1f);
        clp.topMargin = dp(8);
        clp.leftMargin = dp(10);
        customBox.setLayoutParams(clp);
        customBox.setText(getSharedPreferences("injector", MODE_PRIVATE).getString("custom", ""));
        row.addView(normalBtn);
        row.addView(customBox);
        col.addView(row);
        normalBtn.setOnClickListener(v -> {
            customBox.clearFocus();
            selectCustom(false);
        });
        customBox.setOnFocusChangeListener((v, has) -> {
            if (has) selectCustom(true);
        });
        customBox.setOnClickListener(v -> selectCustom(true));
        customBox.addTextChangedListener(new android.text.TextWatcher() {
            public void beforeTextChanged(CharSequence c, int a, int b, int d) {}
            public void onTextChanged(CharSequence c, int a, int b, int d) {}
            public void afterTextChanged(android.text.Editable e) {
                selectCustom(true);
                getSharedPreferences("injector", MODE_PRIVATE).edit().putString("custom", e.toString().trim()).apply();
            }
        });

        Button inject = button("Inject menu", ACCENT);
        Button status = button("Check status", ACCENT_DARK);
        Button open = button("Open game", ACCENT_DARK);
        Button update = button("Download latest menu", ACCENT_DARK);
        Button remove = button("Remove menu", DANGER);
        Button diag = button("Collect crash info", ACCENT_DARK);
        Button copy = button("Copy log", ACCENT_DARK);
        for (Button b : new Button[]{inject, status, open, update, remove, diag, copy}) col.addView(b);
        diag.setOnClickListener(v -> withTarget(pkg -> run(() -> collectCrashInfo(pkg))));
        copy.setOnClickListener(v -> {
            android.content.ClipboardManager cm =
                    (android.content.ClipboardManager) getSystemService(CLIPBOARD_SERVICE);
            cm.setPrimaryClip(android.content.ClipData.newPlainText("Nulls injector log", logView.getText()));
            android.widget.Toast.makeText(this, "Log copied", android.widget.Toast.LENGTH_SHORT).show();
        });
        inject.setOnClickListener(v -> withTarget(pkg -> run(() -> inject(pkg, false))));
        status.setOnClickListener(v -> withTarget(pkg -> run(() -> status(pkg))));
        open.setOnClickListener(v -> withTarget(pkg -> run(() -> openGame(pkg))));
        update.setOnClickListener(v -> run(this::downloadLatest));
        remove.setOnClickListener(v -> withTarget(pkg -> run(() -> remove(pkg))));

        TextView logTitle = label("Log", 13, DIM, true);
        logTitle.setPadding(0, dp(18), 0, dp(6));
        col.addView(logTitle);
        logView = label("", 12, TEXT, false);
        logView.setTypeface(Typeface.MONOSPACE);
        logView.setTextIsSelectable(true);
        logView.setPadding(dp(12), dp(12), dp(12), dp(12));
        logView.setBackground(rounded(CARD, 0x14FFFFFF));
        logView.setMinHeight(dp(160));
        col.addView(logView);

        setContentView(scroll);
        selectCustom(false);

        // If the injector itself crashed last time, show why.
        final File own = new File(getFilesDir(), "injector_crash.txt");
        if (own.isFile()) {
            try (BufferedReader br = new BufferedReader(new java.io.FileReader(own))) {
                StringBuilder sb = new StringBuilder();
                String l;
                while ((l = br.readLine()) != null && sb.length() < 3000) sb.append(l).append('\n');
                log("The injector crashed last time:\n" + sb);
            } catch (Exception ignored) {
            }
            own.delete();
        }
        final Thread.UncaughtExceptionHandler prev = Thread.getDefaultUncaughtExceptionHandler();
        Thread.setDefaultUncaughtExceptionHandler((th, ex) -> {
            try (java.io.PrintWriter pw = new java.io.PrintWriter(new FileOutputStream(own))) {
                pw.println("Injector " + BuildInfo.VERSION + " on thread " + th.getName());
                ex.printStackTrace(pw);
            } catch (Exception ignored) {
            }
            if (prev != null) prev.uncaughtException(th, ex);
        });
        run(() -> {
            Shell r = su("id");
            boolean ok = r.code == 0 && r.out.contains("uid=0");
            ui.post(() -> {
                rootView.setText(ok ? "Root: granted" : "Root: not available – allow this app in your root manager");
                rootView.setTextColor(ok ? 0xFF7CE0A0 : 0xFFFF8A8A);
            });
        });
    }

    void selectCustom(boolean custom) {
        customSelected = custom;
        normalBtn.setBackground(rounded(custom ? ACCENT_DARK : ACCENT, 0));
        customBox.setBackground(rounded(custom ? ACCENT : ACCENT_DARK, 0));
    }

    /** Package names only: letters, digits, underscores, separated by dots. Also keeps shell commands safe. */
    static boolean validPackage(String p) {
        return p.matches("[A-Za-z][A-Za-z0-9_]*(\\.[A-Za-z][A-Za-z0-9_]*)+") && p.length() <= 200;
    }

    void withTarget(java.util.function.Consumer<String> action) {
        String pkg = customSelected ? customBox.getText().toString().trim() : NORMAL_PKG;
        if (!validPackage(pkg)) {
            log(pkg.isEmpty() ? "Type a package name in the second box first."
                    : "\"" + pkg + "\" isn't a valid package name (example: nullsroyale.rel.free).");
            return;
        }
        target = pkg;
        action.accept(pkg);
    }

    void log(String s) {
        String line = new SimpleDateFormat("HH:mm:ss", Locale.US).format(new Date()) + "  " + s + "\n";
        ui.post(() -> logView.append(line));
    }

    void run(Runnable r) {
        worker.execute(() -> {
            try {
                r.run();
            } catch (Throwable e) {
                log("Error: " + e);
            }
        });
    }

    // ---------------------------------------------------------------- root shell

    static class Shell {
        int code = -1;
        String out = "";
    }

    Shell su(String script) {
        Shell r = new Shell();
        try {
            Process p = new ProcessBuilder("su").redirectErrorStream(true).start();
            try (Writer w = new OutputStreamWriter(p.getOutputStream())) {
                w.write(script);
                w.write("\nexit\n");
            }
            StringBuilder sb = new StringBuilder();
            try (BufferedReader br = new BufferedReader(new InputStreamReader(p.getInputStream()))) {
                String l;
                while ((l = br.readLine()) != null) sb.append(l).append('\n');
            }
            r.code = p.waitFor();
            r.out = sb.toString().trim();
        } catch (Exception e) {
            r.out = "su failed: " + e.getMessage();
        }
        return r;
    }

    static String q(String s) {
        return "'" + s.replace("'", "'\\''") + "'";
    }

    /** Install path of pkg's base.apk, only if its folder really belongs to pkg. */
    String apkPath(String pkg) {
        String p = apkPathRaw(pkg);
        if (p == null) return null;
        String dir = new File(p).getParentFile().getName();  // e.g. nullsroyale.rel.free-AbC123==
        if (!dir.equals(pkg) && !dir.startsWith(pkg + "-")) {
            log("Android returned " + p + " for " + pkg + ", which belongs to a different app; not touching it.");
            return null;
        }
        return p;
    }

    String apkPathRaw(String pkg) {
        Shell r = su("pm path " + pkg);
        for (String l : r.out.split("\n")) {
            if (l.startsWith("package:") && l.endsWith("base.apk")) return l.substring(8).trim();
        }
        for (String l : r.out.split("\n")) {
            if (l.startsWith("package:")) return l.substring(8).trim();
        }
        return null;
    }

    // ---------------------------------------------------------------- actions

    /** Copies a bundled or downloaded library into our cache so root can read it. */
    File stage(String name) throws Exception {
        File dir = new File(getCacheDir(), "stage");
        dir.mkdirs();
        File out = new File(dir, name);
        File downloaded = new File(getFilesDir(), name);
        InputStream in = downloaded.isFile() ? new java.io.FileInputStream(downloaded) : getAssets().open(name);
        try (InputStream i = in; OutputStream o = new FileOutputStream(out)) {
            byte[] buf = new byte[1 << 16];
            int n;
            while ((n = i.read(buf)) > 0) o.write(buf, 0, n);
        }
        out.setReadable(true, false);
        return out;
    }

    void inject(String pkg, boolean force) {
        log("Injecting into " + pkg + "…");
        String apk = apkPath(pkg);
        if (apk == null) {
            log(pkg + " is not installed.");
            return;
        }
        if (!force) {
            long crc = -1;
            try (ZipFile z = new ZipFile(apk)) {
                ZipEntry e = z.getEntry("lib/arm64-v8a/libg.so");
                if (e != null) crc = e.getCrc();
            } catch (Exception e) {
                log("Couldn't read the game version (" + e.getMessage() + ").");
            }
            if (crc != EXPECTED_LIBG_CRC) {
                // The menu reads and hooks the game at addresses that only exist in this exact
                // Nulls v16 build; on anything else it can only misbehave or crash, and replacing
                // another game's libscid_sdk.so breaks it outright. So don't offer to force it.
                log("Not injecting: " + pkg + " isn't the Nulls v16 build this menu was made for ("
                        + (crc == -1 ? "game version couldn't be read" : "libg CRC " + Long.toHexString(crc))
                        + "). Nothing was changed.");
                return;
            }
            log("Game version matches Nulls v16.");
        }
        try {
            boolean normal = !pkg.equals(MOD_PKG);  // only the old mod APK has the loader built in
            File menu = stage(MENU);
            File scid = normal ? stage(SCID) : null;
            String app = new File(apk).getParent();
            String lib = app + "/lib";
            String d = lib + "/arm64";
            StringBuilder s = new StringBuilder();
            s.append("set -e\n");
            s.append("mkdir -p ").append(q(d)).append('\n');
            s.append("cp ").append(q(menu.getPath())).append(' ').append(q(d + "/" + MENU)).append('\n');
            if (normal) {
                s.append("if [ -f ").append(q(d + "/" + SCID)).append(" ] && [ ! -f ").append(q(d + "/" + SCID + ".orig"))
                        .append(" ]; then cp ").append(q(d + "/" + SCID)).append(' ').append(q(d + "/" + SCID + ".orig"))
                        .append("; fi\n");
                s.append("cp ").append(q(scid.getPath())).append(' ').append(q(d + "/" + SCID)).append('\n');
            }
            s.append("chown -R system:system ").append(q(lib)).append('\n');
            s.append("chmod 755 ").append(q(lib)).append(' ').append(q(d)).append('\n');
            s.append("chmod 644 ").append(q(d + "/" + MENU)).append('\n');
            if (normal) s.append("chmod 644 ").append(q(d + "/" + SCID)).append('\n');
            s.append("chcon -R u:object_r:apk_data_file:s0 ").append(q(lib)).append('\n');
            s.append("am force-stop ").append(pkg).append('\n');
            s.append("echo INJECTED\n");
            Shell r = su(s.toString());
            if (r.out.contains("INJECTED")) {
                log("Done: " + d);
                log("The game was closed so it loads the menu; reopening it now.");
                log("When it's fully open, come back and tap \"Check status\".");
                ui.postDelayed(() -> run(() -> openGame(pkg)), 800);
            } else {
                log("Failed (" + r.code + "): " + r.out);
            }
        } catch (Exception e) {
            log("Failed: " + e);
        }
    }

    void remove(String pkg) {
        String apk = apkPath(pkg);
        if (apk == null) {
            log(pkg + " is not installed.");
            return;
        }
        String d = new File(apk).getParent() + "/lib/arm64";
        String s = "rm -f " + q(d + "/" + MENU) + "\n"
                + (!pkg.equals(MOD_PKG)
                ? "if [ -f " + q(d + "/" + SCID + ".orig") + " ]; then mv -f " + q(d + "/" + SCID + ".orig") + " "
                + q(d + "/" + SCID) + "; else rm -f " + q(d + "/" + SCID) + "; fi\n"
                : "")
                + "am force-stop " + pkg + "\necho REMOVED\n";
        Shell r = su(s);
        log(r.out.contains("REMOVED") ? "Removed the injected menu from " + pkg + "." : "Failed: " + r.out);
    }

    void status(String pkg) {
        String apk = apkPath(pkg);
        if (apk == null) {
            log(pkg + " is not installed.");
            return;
        }
        String d = new File(apk).getParent() + "/lib/arm64";
        Shell present = su("[ -f " + q(d + "/" + MENU) + " ] && echo YES || echo NO");
        log("Injected file present: " + (present.out.contains("YES") ? "yes" : "no"));
        Shell pid = su("pidof " + pkg);
        if (pid.out.isEmpty() || pid.code != 0) {
            log("The game isn't running. Open it, then check again.");
            return;
        }
        String p = pid.out.split("\\s+")[0];
        Shell m = su("grep -m 1 " + MENU + " /proc/" + p + "/maps");
        if (m.out.isEmpty()) log("No menu loaded yet (wait until the game is fully open).");
        else if (m.out.contains(d)) log("Injected menu is loaded.");
        else if (m.out.contains(".apk")) log("The menu built into the APK is loaded (not the injected one).");
        else log("Menu loaded from: " + m.out);
    }

    /** Gathers what's needed to find a crash: Android's crash log, the menu's own log, the files. */
    void collectCrashInfo(String pkg) {
        log("Collecting crash info for " + pkg + "…");
        String apk = apkPath(pkg);
        String d = apk == null ? "(not installed)" : new File(apk).getParent() + "/lib/arm64";
        String s = "echo '== device'\n"
                + "getprop ro.product.model; getprop ro.build.version.release; getprop ro.build.version.sdk\n"
                + "echo '== injector'; echo " + q(getPackageName() + " " + BuildInfo.VERSION) + "\n"
                + "echo '== files'; ls -lZ " + q(d) + " 2>&1\n"
                + "echo '== menu crash log'; tail -c 1500 " + q("/data/data/" + pkg + "/hud/crash.txt") + " 2>&1\n"
                + "echo '== crash buffer'; logcat -b crash -d -t 400 2>&1 | tail -n 90\n"
                + "echo '== app log'; logcat -d -t 4000 2>&1 | grep -iE "
                + q("clashserverlua|scid|linker|UnsatisfiedLink|dlopen|FATAL|SIGSEGV|SIGABRT|Abort message|backtrace|#0[0-9] pc|" + pkg)
                + " | tail -n 90\n";
        Shell r = su(s);
        log("\n" + r.out);
        log("Done. Tap \"Copy log\" and paste it to me.");
    }

    void openGame(String pkg) {
        Intent i = getPackageManager().getLaunchIntentForPackage(pkg);
        if (i != null) {
            ui.post(() -> startActivity(i));
            return;
        }
        // apps we can't see without extra permissions: launch through root
        Shell r = su("monkey -p " + pkg + " -c android.intent.category.LAUNCHER 1");
        if (r.out.contains("No activities found") || r.code != 0) log("Couldn't open " + pkg + " (is it installed?).");
    }

    void downloadLatest() {
        for (String name : new String[]{MENU}) {
            try {
                log("Downloading " + name + "…");
                HttpURLConnection c = (HttpURLConnection) new URL(RAW + name).openConnection();
                c.setConnectTimeout(15000);
                c.setReadTimeout(30000);
                if (c.getResponseCode() != 200) {
                    log("  failed: HTTP " + c.getResponseCode());
                    continue;
                }
                File tmp = new File(getFilesDir(), name + ".part");
                try (InputStream in = c.getInputStream(); OutputStream o = new FileOutputStream(tmp)) {
                    byte[] buf = new byte[1 << 16];
                    int n;
                    while ((n = in.read(buf)) > 0) o.write(buf, 0, n);
                }
                byte[] head = new byte[5];
                try (InputStream in = new java.io.FileInputStream(tmp)) {
                    if (in.read(head) != 5) throw new Exception("empty file");
                }
                if (head[0] != 0x7f || head[1] != 'E' || head[2] != 'L' || head[3] != 'F' || head[4] != 2
                        || tmp.length() < 500_000) {
                    tmp.delete();
                    log("  not a valid 64-bit library; kept the previous one.");
                    continue;
                }
                File dst = new File(getFilesDir(), name);
                if (!tmp.renameTo(dst)) throw new Exception("rename failed");
                log("  ok (" + dst.length() / 1024 + " KB). Tap \"Inject menu\" to use it.");
            } catch (Exception e) {
                log("  failed: " + e.getMessage());
            }
        }
    }
}
