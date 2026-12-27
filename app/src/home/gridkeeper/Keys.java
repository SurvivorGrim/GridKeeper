package home.gridkeeper;

import android.content.*;
import android.security.keystore.*;
import android.util.Base64;
import java.security.KeyStore;
import javax.crypto.*;
import javax.crypto.spec.GCMParameterSpec;

/** This phone's WireGuard key, made here and stored encrypted. The phone's security chip only opens it just after an unlock. */
final class Keys {
  private static final String NAME = "tunnel";
  static SharedPreferences prefs(Context c) { return c.getSharedPreferences("tunnel", Context.MODE_PRIVATE); }

  private static Cipher cipher(int mode, byte[] iv) throws Exception {
    KeyStore ks = KeyStore.getInstance("AndroidKeyStore"); ks.load(null);
    SecretKey k = (SecretKey) ks.getKey(NAME, null);
    Cipher c = Cipher.getInstance("AES/GCM/NoPadding");
    if (iv == null) c.init(mode, k); else c.init(mode, k, new GCMParameterSpec(128, iv));
    return c;
  }

  private static void make(boolean chip) throws Exception {
    KeyGenParameterSpec.Builder b = new KeyGenParameterSpec.Builder(NAME, KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
      .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).setKeySize(256)
      .setUserAuthenticationRequired(true).setUnlockedDeviceRequired(true).setIsStrongBoxBacked(chip);
    if (android.os.Build.VERSION.SDK_INT >= 30) b.setUserAuthenticationParameters(30, KeyProperties.AUTH_BIOMETRIC_STRONG | KeyProperties.AUTH_DEVICE_CREDENTIAL);
    KeyGenerator g = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore"); g.init(b.build()); g.generateKey();
  }

  /** The private key. Makes a new pair the first time, or if the stored one can no longer be opened. Call right after an unlock. */
  static String open(Context c) throws Exception {
    SharedPreferences p = prefs(c);
    String box = p.getString("box", null), iv = p.getString("iv", null);
    if (box != null && iv != null) {
      try { return new String(cipher(Cipher.DECRYPT_MODE, Base64.decode(iv, 0)).doFinal(Base64.decode(box, 0)), "US-ASCII"); }
      catch (KeyPermanentlyInvalidatedException | AEADBadTagException | NullPointerException e) { p.edit().clear().commit(); }   // the screen lock was removed: start over
    }
    String[] pair = Tunnel.newKey(c);
    try { make(true); } catch (StrongBoxUnavailableException e) { make(false); }
    Cipher k = cipher(Cipher.ENCRYPT_MODE, null);
    String sealed = Base64.encodeToString(k.doFinal(pair[0].getBytes("US-ASCII")), Base64.NO_WRAP);
    p.edit().clear().putString("box", sealed).putString("iv", Base64.encodeToString(k.getIV(), Base64.NO_WRAP)).putString("pub", pair[1]).commit();
    return pair[0];
  }
}
