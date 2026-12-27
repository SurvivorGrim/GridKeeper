package home.gridkeeper;

import android.app.*;
import android.content.*;
import android.content.pm.ServiceInfo;
import android.media.AudioAttributes;
import android.media.RingtoneManager;
import android.os.*;
import android.webkit.CookieManager;
import javax.net.ssl.SSLSocketFactory;
import org.json.JSONArray;
import org.json.JSONObject;

/** Asks the hub every 15 seconds whether the grid is down, and rings if it is. Also tells about a low battery, a silent board or a missing hub. Only runs when switched on for this device. */
public class Watch extends Service {
  static final String OFF = "home.gridkeeper.OFF", QUIET = "home.gridkeeper.QUIET";
  private static final int ONGOING = 1, ALERT = 2, HUB = 3, WARN = 100;
  private static final long CLEAR = 10 * 60000;   // a problem has to be gone this long before it can notify again
  private HandlerThread thread;
  private Handler work;
  private PowerManager.WakeLock awake;
  private SSLSocketFactory sockets;
  private NotificationManager notes;
  private String said = "";
  private int misses = 0;

  static SharedPreferences prefs(Context c) { return c.getSharedPreferences("watch", MODE_PRIVATE); }
  static boolean on(Context c) { return prefs(c).getBoolean("on", false); }
  static void start(Context c) { c.startForegroundService(new Intent(c, Watch.class)); }

  @Override public void onCreate() {
    super.onCreate();
    notes = getSystemService(NotificationManager.class);
    notes.createNotificationChannel(new NotificationChannel("watch", "Watching for blackouts", NotificationManager.IMPORTANCE_MIN));
    notes.createNotificationChannel(new NotificationChannel("info", "Power is back, sign-in needed", NotificationManager.IMPORTANCE_DEFAULT));
    NotificationChannel loud = new NotificationChannel("blackout", "Blackout alarm", NotificationManager.IMPORTANCE_HIGH);
    loud.setSound(RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM), new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ALARM).build());
    notes.createNotificationChannel(new NotificationChannel("warn", "Low battery, silent board, hub not answering", NotificationManager.IMPORTANCE_HIGH));
    loud.enableVibration(true); loud.setLockscreenVisibility(Notification.VISIBILITY_PUBLIC);
    notes.createNotificationChannel(loud);
    awake = getSystemService(PowerManager.class).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "gridkeeper:watch");
    thread = new HandlerThread("watch"); thread.start(); work = new Handler(thread.getLooper());
  }

  @Override public int onStartCommand(Intent i, int flags, int id) {
    Notification n = ongoing(said.isEmpty() ? "Starting" : said);
    if (Build.VERSION.SDK_INT >= 34) startForeground(ONGOING, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE); else startForeground(ONGOING, n);
    String what = i == null ? null : i.getAction();
    if (OFF.equals(what)) { prefs(this).edit().putBoolean("on", false).putBoolean("offered", false).apply(); notes.cancel(ALERT); stopForeground(STOP_FOREGROUND_REMOVE); stopSelf(); return START_NOT_STICKY; }
    if (QUIET.equals(what)) notes.cancel(ALERT);
    if (!awake.isHeld()) awake.acquire();
    work.removeCallbacks(look); work.post(look);
    return START_STICKY;
  }

  private final Runnable look = new Runnable() {
    @Override public void run() {
      try { check(); if (misses >= 20) notes.cancel(HUB); misses = 0; }
      catch (Exception e) {
        if (++misses >= 4) say("Can't reach the hub. No alerts until it answers.");
        // 5 minutes without an answer. Not on the phone: away from home that's normal
        if (misses == 20 && !getResources().getBoolean(R.bool.phone)) warn(HUB, "The hub isn't answering", "No readings, controls or blackout alerts until it's back. Check its power and network.");
      }
      work.postDelayed(this, 15000);
    }
  };

  private void check() throws Exception {
    if (sockets == null) sockets = Hub.sockets(this);
    String hub = getString(R.string.hub), a = Hub.get(hub, "/api/alert", CookieManager.getInstance().getCookie(hub), sockets);
    SharedPreferences p = prefs(this);
    if (a.equals("401")) {
      say("Signed out. Open Grid Keeper and sign in to get alerts.");
      if (!p.getBoolean("asked", false)) { p.edit().putBoolean("asked", true).apply(); alert("info", "Sign in to Grid Keeper", "Blackout alerts are paused until you sign in again.", false); }
      return;
    }
    if (p.getBoolean("asked", false)) { p.edit().putBoolean("asked", false).apply(); notes.cancel(ALERT); }
    JSONObject o = new JSONObject(a);
    warnings(o.optJSONArray("warn"));
    long id = o.optLong("id"), rang = p.getLong("rang", 0), over = p.getLong("over", 0);
    boolean down = o.optBoolean("down");
    String soc = o.isNull("soc") ? "" : "Delta Pro Ultra at " + o.optInt("soc") + "%";
    if (down) {
      String use = o.isNull("use") ? "" : ", house using " + o.optInt("use") + "w";
      say("BLACKOUT. " + soc + use);
      // Ring once for each outage, and again if the power came back and failed again
      if (id != rang || id == over) { p.edit().putLong("rang", id).putLong("over", 0).apply(); alert("blackout", "Blackout: the grid is down", soc + use + ".", true); }
    } else {
      say("Watching. The grid is up.");
      if (id != 0 && id == rang && id != over) { p.edit().putLong("over", id).apply(); alert("info", "Grid is back", "The power was out for " + Math.max(1, Math.round(o.optLong("secs") / 60.0)) + " min. " + soc + ".", false); }
    }
  }

  /** One notification for each problem while it lasts. */
  private void warnings(JSONArray list) throws Exception {
    if (list == null) return;
    long now = System.currentTimeMillis();
    JSONObject old = new JSONObject(prefs(this).getString("warned", "{}")), next = new JSONObject();
    for (int i = 0; i < list.length(); i++) {
      JSONArray w = list.getJSONArray(i); String key = w.getString(0);
      if (!old.has(key)) warn(WARN + (key.hashCode() & 0xffff), w.getString(1), w.getString(2));
      next.put(key, now);
    }
    for (java.util.Iterator<String> it = old.keys(); it.hasNext(); ) {
      String key = it.next(); if (next.has(key)) continue;
      if (now - old.getLong(key) < CLEAR) next.put(key, old.getLong(key)); else notes.cancel(WARN + (key.hashCode() & 0xffff));
    }
    if (!next.toString().equals(old.toString())) prefs(this).edit().putString("warned", next.toString()).apply();
  }
  private void warn(int id, String title, String text) {
    notes.notify(id, new Notification.Builder(this, "warn").setSmallIcon(R.drawable.bolt).setContentTitle(title).setContentText(text)
      .setColor(0xffe0a030).setContentIntent(open()).setAutoCancel(true).setVisibility(Notification.VISIBILITY_PUBLIC).build());
  }

  private PendingIntent open() { return PendingIntent.getActivity(this, 0, new Intent(this, Main.class), PendingIntent.FLAG_IMMUTABLE); }
  private PendingIntent act(String what) { return PendingIntent.getService(this, what.hashCode(), new Intent(this, Watch.class).setAction(what), PendingIntent.FLAG_IMMUTABLE); }

  private Notification ongoing(String text) {
    return new Notification.Builder(this, "watch").setSmallIcon(R.drawable.bolt).setContentTitle("Grid Keeper").setContentText(text).setOngoing(true).setShowWhen(false)
      .setContentIntent(open()).addAction(new Notification.Action.Builder(null, "Turn alerts off", act(OFF)).build()).build();
  }
  private void say(String text) { if (!text.equals(said)) { said = text; notes.notify(ONGOING, ongoing(text)); } }

  private void alert(String channel, String title, String text, boolean loud) {
    Notification.Builder b = new Notification.Builder(this, channel).setSmallIcon(R.drawable.bolt).setContentTitle(title).setContentText(text)
      .setColor(loud ? 0xfff0555a : 0xff2fbf5b).setContentIntent(open()).setAutoCancel(true).setVisibility(Notification.VISIBILITY_PUBLIC);
    if (loud) b.setCategory(Notification.CATEGORY_ALARM).addAction(new Notification.Action.Builder(null, "Silence", act(QUIET)).build());
    Notification n = b.build();
    if (loud) n.flags |= Notification.FLAG_INSISTENT;   // keeps ringing until opened or silenced
    notes.cancel(ALERT); notes.notify(ALERT, n);
  }

  @Override public void onDestroy() { work.removeCallbacksAndMessages(null); thread.quitSafely(); if (awake.isHeld()) awake.release(); super.onDestroy(); }
  @Override public IBinder onBind(Intent i) { return null; }
}
