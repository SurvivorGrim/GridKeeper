package home.gridkeeper;

import android.app.Activity;
import android.graphics.Color;
import android.net.Uri;
import android.net.http.SslError;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.Gravity;
import android.view.View;
import android.view.WindowInsets;
import android.webkit.*;
import android.widget.*;
import java.security.cert.X509Certificate;
import java.util.Arrays;

/** Shows the hub's own pages. Talks to that one address only, and only if it presents the hub's own certificate. */
public class Main extends Activity {
  private final Handler clock = new Handler(Looper.getMainLooper());
  private final Runnable again = this::load;
  private String hub;
  private byte[] pinned;
  private FrameLayout root;
  private WebView web;
  private LinearLayout down;
  private TextView why;
  private boolean failed, shown;
  // Phone version only: hidden behind the phone's own fingerprint or PIN every time it's opened
  private boolean phone, locked, asking;
  private LinearLayout lock;
  private TextView lockWhy;
  // Phone version only: the way home when the hub can't be reached directly
  private final java.util.concurrent.ExecutorService work = java.util.concurrent.Executors.newSingleThreadExecutor();
  private volatile String priv;
  private Tunnel tunnel;
  private int turn;            // goes up at every lock and every new attempt, so late answers are ignored
  private boolean direct, asked;

  @Override protected void onCreate(Bundle b) {
    super.onCreate(b);
    hub = getString(R.string.hub);
    pinned = Hub.pinned(this);
    phone = locked = getResources().getBoolean(R.bool.phone);
    if (phone) getWindow().addFlags(android.view.WindowManager.LayoutParams.FLAG_SECURE);   // blank in recent apps and screenshots

    root = new FrameLayout(this);
    root.setBackgroundColor(getColor(R.color.back));
    root.setOnApplyWindowInsetsListener((v, i) -> {   // keeps the page clear of the system bars, camera and keyboard
      if (android.os.Build.VERSION.SDK_INT >= 30) {
        android.graphics.Insets s = i.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout() | WindowInsets.Type.ime());
        v.setPadding(s.left, s.top, s.right, s.bottom);
        return WindowInsets.CONSUMED;
      }
      return v.onApplyWindowInsets(i);
    });
    if (android.os.Build.VERSION.SDK_INT >= 30) getWindow().setDecorFitsSystemWindows(false);

    int p = (int) (24 * getResources().getDisplayMetrics().density);
    down = new LinearLayout(this);
    down.setOrientation(LinearLayout.VERTICAL); down.setGravity(Gravity.CENTER); down.setPadding(p, p, p, p);
    down.setBackgroundColor(getColor(R.color.back)); down.setClickable(true);
    TextView title = new TextView(this);
    title.setText("Can't reach the hub"); title.setTextSize(24); title.setTextColor(Color.WHITE); title.setGravity(Gravity.CENTER);
    why = new TextView(this);
    why.setTextSize(16); why.setTextColor(0xffb8c4d2); why.setGravity(Gravity.CENTER); why.setPadding(0, p / 2, 0, p);
    Button retry = new Button(this);
    retry.setText("Try again"); retry.setAllCaps(false); retry.setOnClickListener(v -> load());
    down.addView(title); down.addView(why);
    down.addView(retry, new LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT));
    down.setVisibility(View.GONE);
    setContentView(root);
    makeWeb();
    root.addView(down);
    if (phone) { makeLock(p); hide(); } else load();
  }

  private void makeLock(int p) {
    lock = new LinearLayout(this);
    lock.setOrientation(LinearLayout.VERTICAL); lock.setGravity(Gravity.CENTER); lock.setPadding(p, p, p, p);
    lock.setBackgroundColor(getColor(R.color.back)); lock.setClickable(true);
    TextView title = new TextView(this);
    title.setText("Grid Keeper is locked"); title.setTextSize(24); title.setTextColor(Color.WHITE); title.setGravity(Gravity.CENTER);
    lockWhy = new TextView(this);
    lockWhy.setTextSize(16); lockWhy.setTextColor(0xffb8c4d2); lockWhy.setGravity(Gravity.CENTER); lockWhy.setPadding(0, p / 2, 0, p);
    Button open = new Button(this);
    open.setText("Unlock"); open.setAllCaps(false); open.setOnClickListener(v -> ask());
    lock.addView(title); lock.addView(lockWhy);
    lock.addView(open, new LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT));
    root.addView(lock);
  }

  private void hide() {
    locked = true; turn++; priv = null; closeTunnel(); clock.removeCallbacksAndMessages(null); web.setVisibility(View.INVISIBLE); lock.setVisibility(View.VISIBLE);
  }

  private void ask() {
    if (!locked || asking || android.os.Build.VERSION.SDK_INT < 30) return;
    asking = true; lockWhy.setText("");
    new android.hardware.biometrics.BiometricPrompt.Builder(this).setTitle("Unlock Grid Keeper")
      .setAllowedAuthenticators(android.hardware.biometrics.BiometricManager.Authenticators.BIOMETRIC_STRONG | android.hardware.biometrics.BiometricManager.Authenticators.DEVICE_CREDENTIAL)
      .build().authenticate(new android.os.CancellationSignal(), getMainExecutor(), new android.hardware.biometrics.BiometricPrompt.AuthenticationCallback() {
        @Override public void onAuthenticationSucceeded(android.hardware.biometrics.BiometricPrompt.AuthenticationResult r) {
          asking = false; locked = false; lock.setVisibility(View.GONE); web.setVisibility(View.VISIBLE);
          load();
        }
        @Override public void onAuthenticationError(int code, CharSequence text) {
          asking = false;
          lockWhy.setText(code == android.hardware.biometrics.BiometricPrompt.BIOMETRIC_ERROR_NO_DEVICE_CREDENTIAL ? "Set a screen lock (PIN or password) on this phone first." : text);
        }
      });
  }

  private void makeWeb() {
    web = new WebView(this);
    web.setBackgroundColor(getColor(R.color.back));
    WebSettings s = web.getSettings();
    try { s.setUserAgentString(s.getUserAgentString() + " GridKeeper/" + getPackageManager().getPackageInfo(getPackageName(), 0).versionName); } catch (android.content.pm.PackageManager.NameNotFoundException e) { }   // so the page can tell when the app is out of date
    s.setJavaScriptEnabled(true); s.setDomStorageEnabled(true);
    s.setAllowFileAccess(false); s.setAllowContentAccess(false);
    s.setMediaPlaybackRequiresUserGesture(false);   // so the page's own alarm can sound
    s.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
    CookieManager.getInstance().setAcceptThirdPartyCookies(web, false);
    web.setWebViewClient(new Client());
    root.addView(web, 0);
  }

  private void load() {
    if (locked) return;
    clock.removeCallbacks(again);
    if (phone) { findWay(); return; }
    failed = false; web.loadUrl(hub + "/");
  }

  /** Straight to the hub when it answers (home Wi-Fi), otherwise through the built-in WireGuard connection. */
  private void findWay() {
    final int mine = ++turn;
    final Tunnel old = tunnel;
    work.execute(() -> {
      String key = priv, trouble = null; Tunnel t = null; boolean near = false;
      android.content.SharedPreferences p = Keys.prefs(this);
      if (key == null) try { key = Keys.open(this); } catch (Exception e) { trouble = "This phone couldn't open its access key (" + e.getClass().getSimpleName() + "). At home on Wi-Fi the app still works."; }
      try { near = Hub.answers(this, hub); } catch (Exception e) { near = false; }
      if (!near && key != null) {
        String peer = p.getString("peer", null);
        if (peer == null) trouble = "Access away from home isn't set up on this phone yet. Open the app once at home, on Wi-Fi.";
        else if (old != null && old.alive()) t = old;
        else try { t = new Tunnel(this, key, peer, p.getString("endpoint", ""), p.getString("addr", ""), Uri.parse(hub).getEncodedAuthority()); }
          catch (Exception e) { trouble = "The built-in connection didn't start (" + e.getMessage() + ")."; }
      }
      final String k = key, bad = trouble; final Tunnel use = t; final boolean n = near;
      runOnUiThread(() -> {
        if (mine != turn || locked || isFinishing()) { if (use != null && use != tunnel) use.close(); return; }
        priv = k; direct = n;
        if (tunnel != null && tunnel != use) tunnel.close();
        tunnel = use;
        if (!n && use == null) { fail(bad); return; }
        route(use, () -> {
          if (mine != turn || locked) return;
          boolean fresh = !shown || failed; failed = false;
          if (fresh) web.loadUrl(hub + "/"); else setUpAway();
          clock.removeCallbacks(look); clock.postDelayed(look, 20000);
        });
      });
    });
  }

  // Leaving the house with the app open: notice within 20 seconds and switch to the built-in connection
  private final Runnable look = this::stillThere;
  private void stillThere() {
    if (locked || failed) return;
    final int mine = turn; final Tunnel t = tunnel; final boolean near = direct;
    work.execute(() -> {
      boolean ok;
      try { ok = near ? Hub.answers(this, hub) : t != null && t.alive(); } catch (Exception e) { ok = false; }
      final boolean good = ok;
      runOnUiThread(() -> { if (mine != turn || locked) return; if (good) clock.postDelayed(look, 20000); else load(); });
    });
  }

  private void route(Tunnel t, Runnable then) {
    if (!androidx.webkit.WebViewFeature.isFeatureSupported(androidx.webkit.WebViewFeature.PROXY_OVERRIDE)) {
      if (t == null) then.run(); else fail("This phone's WebView is too old for the built-in connection.");
      return;
    }
    androidx.webkit.ProxyController c = androidx.webkit.ProxyController.getInstance();
    if (t == null) c.clearProxyOverride(getMainExecutor(), then);
    else c.setProxyOverride(new androidx.webkit.ProxyConfig.Builder().addProxyRule("http://127.0.0.1:" + t.port).build(), getMainExecutor(), then);
  }

  private void closeTunnel() { if (tunnel != null) { tunnel.close(); tunnel = null; } }

  /** At home and signed in: hands the hub the public half of this phone's key, and picks up the router's details once it's approved. */
  private void setUpAway() {
    final String cookie = CookieManager.getInstance().getCookie(hub), pub = Keys.prefs(this).getString("pub", null);
    if (!phone || locked || !direct || pub == null || cookie == null) return;
    final int mine = turn;
    work.execute(() -> {
      String a;
      try { a = Hub.post(this, hub, "/api/vpn", cookie, new org.json.JSONObject().put("pub", pub).toString()); } catch (Exception e) { return; }
      runOnUiThread(() -> {
        if (mine != turn || locked || isFinishing()) return;
        try {
          org.json.JSONObject o = new org.json.JSONObject(a);
          android.content.SharedPreferences p = Keys.prefs(this);
          if (o.getBoolean("ready")) {
            boolean first = !p.contains("peer");
            p.edit().putString("peer", o.getString("peer")).putString("endpoint", o.getString("endpoint")).putString("addr", o.getString("addr")).apply();
            if (first) new android.app.AlertDialog.Builder(this).setTitle("Ready to use away from home").setMessage("Grid Keeper now connects by itself wherever this phone has internet.").setPositiveButton("OK", null).show();
          } else {
            if (!asked) { asked = true; new android.app.AlertDialog.Builder(this).setTitle("Access away from home").setMessage("This phone is asking for access. Check that this code matches before approving it:\n\n" + o.getString("code")).setPositiveButton("OK", null).show(); }
            clock.postDelayed(this::setUpAway, 10000);
          }
        } catch (org.json.JSONException e) { /* an older hub: nothing to set up */ }
      });
    });
  }

  private void fail(String text) {
    failed = true; shown = false; why.setText(text); down.setVisibility(View.VISIBLE);
    clock.removeCallbacks(again); clock.postDelayed(again, 5000);
  }

  // Once, after signing in: should this device ring when the power goes out?
  private void offer() {
    String c = CookieManager.getInstance().getCookie(hub);
    if (c == null || !c.contains("s=") || isFinishing()) return;
    if (Watch.on(this)) { Watch.start(this); return; }
    if (Watch.prefs(this).getBoolean("offered", false)) return;
    Watch.prefs(this).edit().putBoolean("offered", true).apply();
    new android.app.AlertDialog.Builder(this).setTitle("Blackout alarm on this device?")
      .setMessage("Grid Keeper can ring here when the grid goes down, even while the screen is off. It keeps a small notification while it watches, and works while this device can reach the hub.")
      .setPositiveButton("Turn on", (d, w) -> enable()).setNegativeButton("Not here", null).show();
  }

  private void enable() {
    if (android.os.Build.VERSION.SDK_INT >= 33 && checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS) != android.content.pm.PackageManager.PERMISSION_GRANTED) {
      requestPermissions(new String[]{android.Manifest.permission.POST_NOTIFICATIONS}, 1); return;
    }
    Watch.prefs(this).edit().putBoolean("on", true).apply(); Watch.start(this);
    Toast.makeText(this, "Blackout alarm is on for this device.", Toast.LENGTH_LONG).show();
  }

  @Override public void onRequestPermissionsResult(int code, String[] what, int[] result) {
    if (result.length > 0 && result[0] == android.content.pm.PackageManager.PERMISSION_GRANTED) enable();
    else Toast.makeText(this, "Without notifications this device can't ring. You can allow them in Android's settings.", Toast.LENGTH_LONG).show();
  }

  private boolean ours(Uri u) { return u != null && hub.equals(u.getScheme() + "://" + u.getEncodedAuthority()); }

  private class Client extends WebViewClient {
    @Override public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
      if (ours(r.getUrl()) && "/app/update".equals(r.getUrl().getPath())) { if (r.isForMainFrame() && r.hasGesture() && !locked) Update.check(Main.this, true); return true; }   // the Update button in Settings
      return !ours(r.getUrl());
    }

    @Override public WebResourceResponse shouldInterceptRequest(WebView v, WebResourceRequest r) {
      String scheme = r.getUrl().getScheme();
      return ours(r.getUrl()) || "data".equals(scheme) || "blob".equals(scheme) ? null : new WebResourceResponse("text/plain", "utf-8", 403, "Blocked", null, new java.io.ByteArrayInputStream(new byte[0]));
    }

    // The hub signs its own certificate, so Android always asks here. Accept exactly that certificate and nothing else.
    @Override public void onReceivedSslError(WebView v, SslErrorHandler h, SslError e) {
      boolean ok = false;
      try {
        X509Certificate c = e.getCertificate().getX509Certificate();
        ok = c != null && ours(Uri.parse(e.getUrl())) && Arrays.equals(c.getEncoded(), pinned) && !e.hasError(SslError.SSL_EXPIRED) && !e.hasError(SslError.SSL_NOTYETVALID) && !e.hasError(SslError.SSL_IDMISMATCH);
      } catch (Exception x) { ok = false; }
      if (ok) h.proceed();
      else { h.cancel(); fail("Something else answered at the hub's address, or this device's date is wrong. Nothing was sent. If the hub was reinstalled, the app needs an update."); }
    }

    // Only our own built-in connection gets its password; the hub itself never asks this way
    @Override public void onReceivedHttpAuthRequest(WebView v, HttpAuthHandler h, String host, String realm) {
      if (tunnel != null && "gridkeeper".equals(realm) && host != null && host.startsWith("127.0.0.1") && h.useHttpAuthUsernamePassword()) h.proceed("app", tunnel.pass); else h.cancel();
    }

    @Override public void onReceivedError(WebView v, WebResourceRequest r, WebResourceError e) {
      if (r.isForMainFrame() && !failed) fail(phone ? (direct ? "Lost the hub. Looking for it again." : "The hub isn't answering. Check that this phone has internet. If home has no power or internet, it can't be reached from away.") : "Check that this device is on the home Wi-Fi. If it uses a VPN, allow local connections in the VPN's settings. Trying again every 5 seconds.");
    }

    @Override public void onPageFinished(WebView v, String url) {
      if (failed || !ours(Uri.parse(url))) return;
      shown = true; down.setVisibility(View.GONE); CookieManager.getInstance().flush(); offer(); setUpAway();
      if (!phone || direct) Update.check(Main.this, false);
    }

    @Override public boolean onRenderProcessGone(WebView v, RenderProcessGoneDetail d) {
      root.removeView(v); v.destroy(); shown = false; makeWeb(); if (locked) web.setVisibility(View.INVISIBLE); load();
      return true;
    }
  }

  @Override public void onBackPressed() { if (!locked && shown && web.canGoBack()) web.goBack(); else moveTaskToBack(true); }
  @Override protected void onResume() { super.onResume(); web.onResume(); Update.resumed(this); if (locked) ask(); else if (failed) load(); }
  @Override protected void onStop() { super.onStop(); if (phone && !asking) hide(); }
  @Override protected void onPause() { super.onPause(); web.onPause(); clock.removeCallbacks(again); CookieManager.getInstance().flush(); }
  @Override protected void onDestroy() { clock.removeCallbacksAndMessages(null); turn++; closeTunnel(); work.shutdown(); root.removeView(web); web.destroy(); super.onDestroy(); }
}
