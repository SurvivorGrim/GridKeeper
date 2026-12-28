package home.gridkeeper;

import android.app.*;
import android.content.*;
import android.content.pm.PackageInstaller;
import android.net.Uri;
import android.os.Build;
import android.provider.Settings;
import android.webkit.CookieManager;
import android.widget.Toast;
import java.io.*;
import java.net.URL;
import java.security.MessageDigest;
import javax.net.ssl.HttpsURLConnection;
import org.json.JSONObject;

/** New versions of this app, kept on the hub. Only fetched from the real hub, and Android itself refuses anything not signed with this app's own key, or older. */
public class Update extends BroadcastReceiver {
  private static final int MOST = 60_000_000;
  private static volatile boolean busy;

  /** Asks the hub for a newer version. asked: the person tapped Update, so always give an answer. */
  static void check(Activity a, boolean asked) {
    if (busy) return;
    final SharedPreferences p = Watch.prefs(a); final long now = System.currentTimeMillis();
    if (!asked && now - p.getLong("updateAsked", 0) < 3600_000L && now >= p.getLong("updateAsked", 0)) return;
    final String hub = a.getString(R.string.hub), cookie = CookieManager.getInstance().getCookie(hub), kind = a.getResources().getBoolean(R.bool.phone) ? "phone" : "tablet";
    busy = true;
    new Thread(() -> {
      try {
        String r = Hub.get(hub, "/api/app", cookie, Hub.sockets(a));
        JSONObject o = r.equals("401") ? null : new JSONObject(r).optJSONObject(kind);
        p.edit().putLong("updateAsked", now).apply();
        long mine = a.getPackageManager().getPackageInfo(a.getPackageName(), 0).getLongVersionCode();
        if (o == null || o.getLong("code") <= mine) { if (asked) say(a, o == null ? "The hub has no app version ready." : "This is the newest version."); return; }
        if (!asked && p.getLong("updateLater", 0) == o.getLong("code") && now - p.getLong("updateLaterAt", 0) < 86_400_000L) return;
        a.runOnUiThread(() -> { if (!a.isFinishing() && !a.isDestroyed()) offer(a, o, hub, cookie, kind); });
      } catch (Exception e) { if (asked) say(a, "The hub isn't answering here. Updates work at home, on Wi-Fi."); }
      finally { busy = false; }
    }).start();
  }

  private static void offer(Activity a, JSONObject o, String hub, String cookie, String kind) {
    boolean may = a.getPackageManager().canRequestPackageInstalls();
    new AlertDialog.Builder(a).setTitle("Grid Keeper " + o.optString("version") + " is ready")
      .setMessage(may ? "The app closes while it updates. Open it again afterwards." : "Android first wants to know if Grid Keeper may install updates. Turn on \"Allow from this source\" on the next screen, then come back here. This is only needed once.")
      .setPositiveButton(may ? "Install" : "Continue", (d, w) -> {
        if (may) { Toast.makeText(a, "Downloading from the hub…", Toast.LENGTH_LONG).show(); fetch(a, o, hub, cookie, kind); }
        else { Watch.prefs(a).edit().putBoolean("updateAllow", true).apply(); a.startActivity(new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:" + a.getPackageName()))); }
      })
      .setNegativeButton("Later", (d, w) -> Watch.prefs(a).edit().putLong("updateLater", o.optLong("code")).putLong("updateLaterAt", System.currentTimeMillis()).apply()).show();
  }

  /** Back from Android's "allow" screen: go on with the update. */
  static void resumed(Activity a) {
    SharedPreferences p = Watch.prefs(a);
    if (p.getBoolean("updateAllow", false)) { p.edit().remove("updateAllow").apply(); if (a.getPackageManager().canRequestPackageInstalls()) check(a, true); }
  }

  private static void fetch(Activity a, JSONObject o, String hub, String cookie, String kind) {
    if (busy) return;
    busy = true; final Context c = a.getApplicationContext();
    new Thread(() -> {
      PackageInstaller all = c.getPackageManager().getPackageInstaller(); int id = -1; boolean sent = false;
      try {
        int size = o.getInt("size"); if (size <= 0 || size > MOST) throw new IOException("size");
        PackageInstaller.SessionParams s = new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL);
        s.setAppPackageName(c.getPackageName()); s.setSize(size);
        if (Build.VERSION.SDK_INT >= 31) s.setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_NOT_REQUIRED);
        id = all.createSession(s);
        HttpsURLConnection k = (HttpsURLConnection) new URL(hub + "/app/" + kind + ".apk").openConnection();
        try (PackageInstaller.Session into = all.openSession(id)) {
          k.setSSLSocketFactory(Hub.sockets(c)); k.setInstanceFollowRedirects(false); k.setConnectTimeout(8000); k.setReadTimeout(20000); k.setUseCaches(false);
          if (cookie != null) k.setRequestProperty("Cookie", cookie);
          if (k.getResponseCode() != 200) throw new IOException("answer " + k.getResponseCode());
          MessageDigest sum = MessageDigest.getInstance("SHA-256"); int n = 0, r; byte[] b = new byte[65536];
          try (InputStream in = k.getInputStream(); OutputStream out = into.openWrite("app", 0, size)) {
            while ((r = in.read(b)) > 0) { n += r; if (n > size) throw new IOException("too long"); sum.update(b, 0, r); out.write(b, 0, r); }
            into.fsync(out);
          }
          StringBuilder hex = new StringBuilder(); for (byte x : sum.digest()) hex.append(String.format("%02x", x & 255));
          if (n != size || !hex.toString().equals(o.getString("sha256"))) throw new IOException("incomplete");
          Intent back = new Intent(c, Update.class);
          into.commit(PendingIntent.getBroadcast(c, id, back, PendingIntent.FLAG_UPDATE_CURRENT | (Build.VERSION.SDK_INT >= 31 ? PendingIntent.FLAG_MUTABLE : 0)).getIntentSender()); sent = true;
        } finally { k.disconnect(); }
      } catch (Exception e) {
        if (id >= 0 && !sent) try { all.abandonSession(id); } catch (Exception x) { /* already gone */ }
        say(a, "The update didn't download (" + e.getMessage() + "). Nothing was changed. Try again.");
      } finally { busy = false; }
    }).start();
  }

  private static void say(Activity a, String text) { a.runOnUiThread(() -> Toast.makeText(a.getApplicationContext(), text, Toast.LENGTH_LONG).show()); }

  /** Android's answer: it wants a tap first, or it didn't work. When it works, the app is replaced and this isn't needed. */
  @Override public void onReceive(Context c, Intent i) {
    int s = i.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE);
    if (s == PackageInstaller.STATUS_PENDING_USER_ACTION) {
      Intent ask = i.getParcelableExtra(Intent.EXTRA_INTENT);
      if (ask != null) c.startActivity(ask.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
    } else if (s != PackageInstaller.STATUS_SUCCESS)
      Toast.makeText(c, s == PackageInstaller.STATUS_FAILURE_ABORTED ? "Update cancelled." : "Android didn't install the update: " + i.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE), Toast.LENGTH_LONG).show();
  }
}
