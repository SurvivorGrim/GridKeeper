package home.gridkeeper;

import android.content.Context;
import android.util.Base64;
import java.io.*;
import java.security.SecureRandom;
import org.json.JSONObject;

/** Runs the built-in WireGuard program (tunnel/main.go) while the app is open and unlocked. */
final class Tunnel {
  final int port;
  final String pass;
  private final Process run;

  private static Process program(Context c, String... more) throws IOException {
    java.util.List<String> a = new java.util.ArrayList<>();
    a.add(c.getApplicationInfo().nativeLibraryDir + "/libtunnel.so"); a.addAll(java.util.Arrays.asList(more));
    return new ProcessBuilder(a).redirectError(new File("/dev/null")).start();
  }
  private static String line(Process p) throws IOException { return new BufferedReader(new InputStreamReader(p.getInputStream(), "US-ASCII")).readLine(); }

  static String[] newKey(Context c) throws IOException {
    Process p = program(c, "key");
    try {
      String l = line(p); String[] k = l == null ? new String[0] : l.split(" ");
      if (k.length != 2 || k[0].length() != 44 || k[1].length() != 44) throw new IOException("no key");
      return k;
    } finally { p.destroy(); }
  }

  Tunnel(Context c, String priv, String peer, String endpoint, String addr, String target) throws Exception {
    byte[] r = new byte[32]; new SecureRandom().nextBytes(r);
    pass = Base64.encodeToString(r, Base64.NO_WRAP | Base64.NO_PADDING | Base64.URL_SAFE);
    run = program(c);
    try {
      String s = new JSONObject().put("Priv", priv).put("Peer", peer).put("Endpoint", endpoint).put("Addr", addr).put("Target", target).put("Pass", pass).toString();
      run.getOutputStream().write((s + "\n").getBytes("US-ASCII")); run.getOutputStream().flush();
      String l = line(run);
      if (l == null || !l.startsWith("PORT ")) throw new IOException("tunnel: " + l);
      port = Integer.parseInt(l.substring(5));
    } catch (Exception e) { run.destroy(); throw e; }
  }
  boolean alive() { return run.isAlive(); }
  void close() { run.destroy(); }
}
