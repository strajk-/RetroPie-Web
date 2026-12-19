package io.github.strajk.retropieweb;

import android.content.Context;
import android.content.SharedPreferences;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;

import java.nio.charset.StandardCharsets;
import java.security.KeyStore;

import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

/** The keys this device got when it paired with arcades, one per arcade (by the arcade's own id). They are kept
 *  encrypted with an AES key that lives in Android's keystore and never leaves it, so a copy of the app's files is
 *  of no use anywhere else. A key that can't be read any more (the keystore was reset) counts as not paired. */
final class Keys {

    private static final String ALIAS = "retropie-web-pairing";
    private final SharedPreferences prefs;

    Keys(Context context) {
        prefs = context.getSharedPreferences("keys", Context.MODE_PRIVATE);
    }

    boolean has(String uid) {
        return uid != null && prefs.contains(uid);
    }

    /** The key for this arcade, or null. */
    String get(String uid) {
        String stored = uid == null ? null : prefs.getString(uid, null);
        if (stored == null) return null;
        try {
            String[] parts = stored.split(":", 2);
            Cipher c = Cipher.getInstance("AES/GCM/NoPadding");
            c.init(Cipher.DECRYPT_MODE, secret(), new GCMParameterSpec(128, Base64.decode(parts[0], Base64.NO_WRAP)));
            return new String(c.doFinal(Base64.decode(parts[1], Base64.NO_WRAP)), StandardCharsets.UTF_8);
        } catch (Exception e) {
            remove(uid);
            return null;
        }
    }

    /** Keeps this arcade's key; false when the keystore refused (then the device is not paired). */
    boolean put(String uid, String key) {
        try {
            Cipher c = Cipher.getInstance("AES/GCM/NoPadding");
            c.init(Cipher.ENCRYPT_MODE, secret());
            byte[] sealed = c.doFinal(key.getBytes(StandardCharsets.UTF_8));
            prefs.edit().putString(uid, Base64.encodeToString(c.getIV(), Base64.NO_WRAP) + ":"
                    + Base64.encodeToString(sealed, Base64.NO_WRAP)).apply();
            return true;
        } catch (Exception e) {
            return false;
        }
    }

    void remove(String uid) {
        if (uid != null) prefs.edit().remove(uid).apply();
    }

    private static SecretKey secret() throws Exception {
        KeyStore ks = KeyStore.getInstance("AndroidKeyStore");
        ks.load(null);
        if (ks.containsAlias(ALIAS)) return (SecretKey) ks.getKey(ALIAS, null);
        KeyGenerator gen = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore");
        gen.init(new KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .build());
        return gen.generateKey();
    }
}
