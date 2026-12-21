package com.lte.tracker;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.view.Window;
import android.util.Base64;
import android.webkit.JavascriptInterface;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.widget.Toast;
import java.io.OutputStream;
import android.widget.FrameLayout;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;

public class MainActivity extends Activity {
    private WebView web;
    private String home;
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
                } catch (Exception e) { Toast.makeText(MainActivity.this, "Could not save: " + e.getMessage(), Toast.LENGTH_LONG).show(); }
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
        web = new WebView(this);
        web.setBackgroundColor(Color.parseColor("#060A1A"));
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setDatabaseEnabled(true);
        s.setCacheMode(WebSettings.LOAD_DEFAULT);
        s.setUserAgentString(s.getUserAgentString() + " LTETrackerApp/1.0");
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
                catch (Exception e) { pickCallback = null; callback.onReceiveValue(null); return false; }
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
        });
        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.parseColor("#060A1A"));
        root.setFitsSystemWindows(true);
        root.addView(web, new FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT));
        setContentView(root);
        if (saved != null) web.restoreState(saved); else web.loadUrl(home + "/login.html");
    }

    private void showOffline() {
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
    protected void onSaveInstanceState(Bundle out) { super.onSaveInstanceState(out); web.saveState(out); }

    @Override
    public void onBackPressed() { if (web.canGoBack()) web.goBack(); else super.onBackPressed(); }
}
