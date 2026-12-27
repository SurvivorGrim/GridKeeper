package home.gridkeeper;

import android.content.Context;
import java.io.*;
import java.net.URL;
import java.security.cert.*;
import java.util.Arrays;
import javax.net.ssl.*;

/** The hub's own certificate, and small requests made outside the page. */
final class Hub {
  static byte[] pinned(Context c) {
    try (InputStream in = c.getResources().openRawResource(R.raw.hub)) {
      return CertificateFactory.getInstance("X.509").generateCertificate(in).getEncoded();
    } catch (Exception e) { throw new IllegalStateException(e); }
  }

  /** Accepts exactly the hub's certificate and nothing else. */
  static SSLSocketFactory sockets(Context c) throws Exception {
    final byte[] want = pinned(c);
    X509TrustManager only = new X509TrustManager() {
      @Override public void checkClientTrusted(X509Certificate[] chain, String type) throws CertificateException { throw new CertificateException("not used"); }
      @Override public void checkServerTrusted(X509Certificate[] chain, String type) throws CertificateException {
        if (chain == null || chain.length == 0 || !Arrays.equals(chain[0].getEncoded(), want)) throw new CertificateException("not the hub");
        chain[0].checkValidity();
      }
      @Override public X509Certificate[] getAcceptedIssuers() { return new X509Certificate[0]; }
    };
    SSLContext s = SSLContext.getInstance("TLS"); s.init(null, new TrustManager[]{only}, null);
    return s.getSocketFactory();
  }

  /** Is the real hub right here? A quick check that sends nothing private. */
  static boolean answers(Context c, String hub) throws Exception {
    URL u = new URL(hub);
    try (java.net.Socket s = new java.net.Socket()) {
      s.connect(new java.net.InetSocketAddress(u.getHost(), u.getPort()), 1200); s.setSoTimeout(2000);
      SSLSocket t = (SSLSocket) sockets(c).createSocket(s, u.getHost(), u.getPort(), true);
      t.startHandshake(); return true;
    }
  }

  static String post(Context c, String hub, String path, String cookie, String body) throws Exception {
    HttpsURLConnection k = (HttpsURLConnection) new URL(hub + path).openConnection();
    try {
      k.setSSLSocketFactory(sockets(c)); k.setInstanceFollowRedirects(false); k.setConnectTimeout(5000); k.setReadTimeout(5000); k.setUseCaches(false);
      k.setRequestMethod("POST"); k.setDoOutput(true);
      k.setRequestProperty("Cookie", cookie); k.setRequestProperty("Content-Type", "application/json"); k.setRequestProperty("Origin", hub);
      try (OutputStream o = k.getOutputStream()) { o.write(body.getBytes("UTF-8")); }
      if (k.getResponseCode() != 200) throw new IOException("answer " + k.getResponseCode());
      try (InputStream in = k.getInputStream()) {
        byte[] b = new byte[2000]; int n = 0, r;
        while (n < b.length && (r = in.read(b, n, b.length - n)) > 0) n += r;
        return new String(b, 0, n, "UTF-8");
      }
    } finally { k.disconnect(); }
  }

  /** Returns the answer, or "401" when signed out. Throws when the hub can't be reached. */
  static String get(String hub, String path, String cookie, SSLSocketFactory sockets) throws IOException {
    HttpsURLConnection k = (HttpsURLConnection) new URL(hub + path).openConnection();
    try {
      k.setSSLSocketFactory(sockets); k.setInstanceFollowRedirects(false); k.setConnectTimeout(8000); k.setReadTimeout(8000); k.setUseCaches(false);
      if (cookie != null) k.setRequestProperty("Cookie", cookie);
      int code = k.getResponseCode();
      if (code == 401) return "401";
      if (code != 200) throw new IOException("answer " + code);
      try (InputStream in = k.getInputStream()) {
        byte[] b = new byte[4096]; int n = 0, r;
        while (n < b.length && (r = in.read(b, n, b.length - n)) > 0) n += r;
        return new String(b, 0, n, "UTF-8");
      }
    } finally { k.disconnect(); }
  }
}
