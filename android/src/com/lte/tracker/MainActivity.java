package com.lte.tracker;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.SystemClock;
import android.util.Base64;
import android.view.Gravity;
import android.view.View;
import android.view.Window;
import android.webkit.JavascriptInterface;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;
import java.io.OutputStream;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;

public class MainActivity extends Activity {
    private WebView web; // null while there is no page: see closePage
    private FrameLayout root;
    private String home;
    private boolean front;
    private long[] deaths = { 0, 0 }; // when the page's process last died
    private ValueCallback<Uri[]> pickCallback;
    private byte[] pendingFile;
    private static final int PICK_FILE = 41, SAVE_FILE = 42;

    // the page calls AndroidBridge.saveFile(name, base64) to export a sheet (blob downloads do not work in a WebView)
    public class Bridge {
        @JavascriptInterface
        public void saveFile(final String name, final String b64) {
            runOnUiThread(new Runnable() { public void run() {
                try {
                    pendingFile = Base64.decode(b64, Base64.DEFAULT);
                    Intent i = new Intent(Intent.ACTION_CREATE_DOCUMENT);
                    i.addCategory(Intent.CATEGORY_OPENABLE);
                    i.setType("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet");
                    i.putExtra(Intent.EXTRA_TITLE, name);
                    startActivityForResult(i, SAVE_FILE);
                } catch (Throwable e) { pendingFile = null; Toast.makeText(MainActivity.this, "Could not save: " + e.getMessage(), Toast.LENGTH_LONG).show(); }
            }});
        }
    }

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        home = getString(R.string.server_url);
        Window w = getWindow();
        w.setStatusBarColor(Color.parseColor("#060A1A"));
        w.setNavigationBarColor(Color.parseColor("#060A1A"));
        root = new FrameLayout(this);
        root.setBackgroundColor(Color.parseColor("#060A1A"));
        root.setFitsSystemWindows(true);
        setContentView(root);
        openPage();
    }

    // The page lives in Android's own WebView, a part of the phone that can be missing, switched off or in the middle of an update. Then
    // making one fails, and without this the app would close by itself as soon as it is opened.
    private void openPage() {
        closePage();
        root.removeAllViews();
        try {
            buildPage();
            root.addView(web, new FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT));
            web.loadUrl(home + "/login.html"); // goes on to the app by itself when signed in
        } catch (Throwable e) {
            closePage();
            showProblem(e.getClass().getSimpleName() + ": " + e.getMessage());
        }
    }

    private void closePage() {
        WebView old = web;
        web = null; pickCallback = null;
        if (old == null) return;
        try { root.removeView(old); old.destroy(); } catch (Throwable e) { }
    }

    private void buildPage() {
        web = new WebView(this);
        web.setBackgroundColor(Color.parseColor("#060A1A"));
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setDatabaseEnabled(true);
        s.setCacheMode(WebSettings.LOAD_DEFAULT);
        s.setUserAgentString(s.getUserAgentString() + " LTETrackerApp/1.3");
        web.addJavascriptInterface(new Bridge(), "AndroidBridge");
        web.setWebChromeClient(new WebChromeClient() {
            // <input type="file">: open the phone's file picker (any file type, so .xlsx always shows)
            @Override
            public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback, FileChooserParams params) {
                if (pickCallback != null) pickCallback.onReceiveValue(null);
                pickCallback = callback;
                Intent i = new Intent(Intent.ACTION_GET_CONTENT);
                i.addCategory(Intent.CATEGORY_OPENABLE);
                i.setType("*/*");
                try { startActivityForResult(Intent.createChooser(i, "Choose the plan"), PICK_FILE); }
                catch (Exception e) { pickCallback = null; callback.onReceiveValue(null); }
                return true;
            }
        });
        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, String url) {
                Uri u = Uri.parse(url);
                Uri h = Uri.parse(home);
                if (u.getHost() != null && u.getHost().equals(h.getHost())) return false;
                try { startActivity(new Intent(Intent.ACTION_VIEW, u)); } catch (Exception e) { }
                return true;
            }
            @Override
            public void onReceivedError(WebView view, int code, String desc, String failingUrl) {
                showOffline();
            }
            @Override
            public void onReceivedError(WebView view, WebResourceRequest req, WebResourceError err) {
                if (req.isForMainFrame()) showOffline();
            }
            // came with Android 8, so there is no @Override; older phones never call it
            public boolean onRenderProcessGone(WebView view, RenderProcessGoneDetail detail) { return pageDied(view, detail != null && detail.didCrash()); }
        });
    }

    // The page runs in a process of its own (Android 8 and later). A phone short of memory kills it, or it crashes; unless the app says it
    // took care of that, Android closes the whole app.
    private boolean pageDied(WebView view, boolean crashed) {
        if (view != web) return true;
        closePage();
        long now = SystemClock.elapsedRealtime(), before = deaths[0];
        deaths[0] = deaths[1]; deaths[1] = now;
        if (before > 0 && now - before < 60000) showProblem(crashed ? "The page stopped 3 times in a minute" : "Not enough free memory");
        else if (front) { openPage(); Toast.makeText(this, "The page was opened again \u00b7 الصفحة اتفتحت من جديد", Toast.LENGTH_LONG).show(); }
        return true; // in the background: onResume opens it again
    }

    // plain Android views: this has to show when no page can
    private void showProblem(String why) {
        root.removeAllViews();
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL); box.setGravity(Gravity.CENTER);
        int pad = (int) (24 * getResources().getDisplayMetrics().density); box.setPadding(pad, pad, pad, pad);
        box.addView(line("The page could not open on this phone\nالصفحة مش راضية تفتح على الموبايل ده", 19, "#EAF2FF"));
        box.addView(line("Update \"Android System WebView\" and Chrome from the Play Store, then try again. Or open it in the browser: it works the same.\n\nحدّث \"Android System WebView\" و Chrome من Play Store وجرّب تاني. أو افتحها من المتصفح، نفس الشغل بالظبط.", 15, "#7FA6D9"));
        button(box, "Try again \u00b7 جرب تاني", new Runnable() { public void run() { openPage(); } });
        button(box, "Update \u00b7 حدّث", new Runnable() { public void run() {
            // Android 7 to 9 show pages with Chrome, the others with a WebView of its own
            String app = Build.VERSION.SDK_INT >= 24 && Build.VERSION.SDK_INT <= 28 ? "com.android.chrome" : "com.google.android.webview";
            if (!open("market://details?id=" + app)) open("https://play.google.com/store/apps/details?id=" + app);
        } });
        button(box, "Open in the browser \u00b7 افتح من المتصفح", new Runnable() { public void run() { open(home + "/login.html"); } });
        box.addView(line(Build.MANUFACTURER + " " + Build.MODEL + " \u00b7 Android " + Build.VERSION.RELEASE + "\n" + why, 11, "#5F7FAE"));
        root.addView(box, new FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT));
    }
    private TextView line(String text, int size, String color) {
        TextView t = new TextView(this);
        t.setText(text); t.setTextSize(size); t.setTextColor(Color.parseColor(color)); t.setGravity(Gravity.CENTER); t.setPadding(0, 0, 0, size);
        return t;
    }
    private void button(LinearLayout box, String text, final Runnable then) {
        Button b = new Button(this);
        b.setText(text); b.setAllCaps(false);
        b.setOnClickListener(new View.OnClickListener() { public void onClick(View v) { then.run(); } });
        box.addView(b);
    }
    private boolean open(String url) {
        try { startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url))); return true; } catch (Exception e) { return false; }
    }

    @Override
    protected void onResume() {
        super.onResume(); front = true;
        if (web != null) web.onResume(); else openPage(); // also after the WebView was updated from the Play Store
    }
    @Override
    protected void onPause() { front = false; if (web != null) web.onPause(); super.onPause(); }
    @Override
    protected void onDestroy() { closePage(); super.onDestroy(); }

    private void showOffline() {
        if (web == null) return;
        String page = "<html><body style='background:#060A1A;color:#EAF2FF;font-family:sans-serif;display:flex;align-items:center;justify-content:center;height:100vh;margin:0;text-align:center'>"
            + "<div><h2>No connection</h2><p style='color:#7FA6D9'>Check the internet and try again<br>مفيش نت - جرب تاني</p>"
            + "<a href='" + home + "/login.html' style='display:inline-block;margin-top:14px;padding:12px 26px;border-radius:12px;background:#0198FF;color:#fff;text-decoration:none;font-weight:bold'>Try again</a></div></body></html>";
        web.loadDataWithBaseURL(home, page, "text/html", "utf-8", null);
    }

    @Override
    protected void onActivityResult(int req, int res, Intent data) {
        if (req == PICK_FILE) {
            Uri[] out = null;
            if (res == RESULT_OK && data != null && data.getData() != null) out = new Uri[] { data.getData() };
            if (pickCallback != null) pickCallback.onReceiveValue(out);
            pickCallback = null;
            return;
        }
        if (req == SAVE_FILE) {
            if (res == RESULT_OK && data != null && data.getData() != null && pendingFile != null) {
                try {
                    OutputStream os = getContentResolver().openOutputStream(data.getData());
                    os.write(pendingFile); os.close();
                    Toast.makeText(this, "Sheet saved ✓", Toast.LENGTH_SHORT).show();
                } catch (Exception e) { Toast.makeText(this, "Could not save: " + e.getMessage(), Toast.LENGTH_LONG).show(); }
            }
            pendingFile = null;
            return;
        }
        super.onActivityResult(req, res, data);
    }

    @Override
    public void onBackPressed() { if (web != null && web.canGoBack()) web.goBack(); else super.onBackPressed(); }
}
