package home.gridkeeper;

import android.content.*;

/** Starts watching again after the device restarts or the app is updated. */
public class Boot extends BroadcastReceiver {
  @Override public void onReceive(Context c, Intent i) {
    String a = i.getAction();
    if ((Intent.ACTION_BOOT_COMPLETED.equals(a) || Intent.ACTION_MY_PACKAGE_REPLACED.equals(a)) && Watch.on(c)) Watch.start(c);
  }
}
