package io.github.strajk.retropieweb;

import android.content.Context;
import android.content.SharedPreferences;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.ConnectException;
import java.net.HttpURLConnection;
import java.net.SocketTimeoutException;
import java.net.URL;
import java.net.UnknownHostException;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;

/** The arcades this device knows, kept in its settings, and the check whether an address is a RetroPie-Web panel.
 *  Used on the main thread only, except {@link #probe}, which blocks and runs on a worker thread. */
final class Arcades {

    static final class Arcade {
        String id, uid, name, accent, logo, host;      // uid: the arcade's own id (/auth/hello), when it has one
        int port;
        Boolean online;                 // null: not checked yet since the app started ("Checking" on the start page)
        boolean paired;                 // this device has a key for it (Keys) that the arcade still knows
        boolean pairing = true;         // the arcade can pair (false: a panel older than pairing, signed in by password)
        long lastSeen;
        long goneUntil;                 // SystemClock time: shutting down or restarting, so not Online before then (not saved)

        /** The panel's address: http://host[:port], IPv6 addresses in brackets. */
        String base() {
            String h = host.indexOf(':') >= 0 && !host.startsWith("[") ? "[" + host + "]" : host;
            return "http://" + h + (port == 80 ? "" : ":" + port);
        }

        JSONObject json() throws JSONException {
            return new JSONObject().put("id", id).put("uid", uid == null ? JSONObject.NULL : uid).put("name", name).put("accent", accent)
                    .put("logo", logo == null ? JSONObject.NULL : logo).put("host", host).put("port", port)
                    .put("online", online == null ? JSONObject.NULL : online).put("paired", paired).put("pairing", pairing)
                    .put("lastSeen", lastSeen);
        }

        static Arcade from(JSONObject o) {
            Arcade a = new Arcade();
            a.id = o.optString("id"); a.uid = o.isNull("uid") ? null : o.optString("uid", null); a.name = o.optString("name", "Arcade"); a.accent = o.optString("accent", "#e2483d");
            a.logo = o.isNull("logo") ? null : o.optString("logo", null); a.host = o.optString("host");
            a.port = o.optInt("port", 80); a.paired = o.optBoolean("paired"); a.pairing = o.optBoolean("pairing", true);
            a.lastSeen = o.optLong("lastSeen");
            return a;
        }
    }

    /** What an address answered: a panel's id, name, colour and logo, or why it is not one. */
    static final class Probe {
        boolean ok, pairing;
        Boolean paired;                 // asked with a key: whether the arcade still knows it (null: not asked)
        String uid, name, accent, logo, error;
    }

    static final class HttpStatus extends IOException {
        final int code;
        HttpStatus(int code) { this(code, null); }
        HttpStatus(int code, String error) { super(error != null ? error : "HTTP " + code); this.code = code; }
    }

    private static final String KEY = "arcades";
    private final SharedPreferences prefs;
    final List<Arcade> list = new ArrayList<>();

    Arcades(Context context) {
        prefs = context.getSharedPreferences("arcades", Context.MODE_PRIVATE);
        try {
            JSONArray arr = new JSONArray(prefs.getString(KEY, "[]"));
            for (int i = 0; i < arr.length(); i++) list.add(Arcade.from(arr.getJSONObject(i)));
        } catch (JSONException e) {
            list.clear();
        }
    }

    Arcade get(String id) {
        for (Arcade a : list) if (a.id.equals(id)) return a;
        return null;
    }

    static String idOf(String host, int port) {
        return host.toLowerCase(java.util.Locale.ROOT) + ":" + port;
    }

    void remove(String id) {
        Arcade a = get(id);
        if (a != null) { list.remove(a); save(); }
    }

    void save() {
        JSONArray arr = new JSONArray();
        try {
            for (Arcade a : list) arr.put(a.json());
        } catch (JSONException ignored) {
        }
        prefs.edit().putString(KEY, arr.toString()).apply();
    }

    /** Whether this arcade answers as a RetroPie-Web panel: /auth/hello (its id, name, colour, logo), or on panels
     *  older than that, its appearance; neither needs a sign-in. With this device's key for it, also whether the
     *  arcade still knows that key (an administrator may have unpaired it). Blocks for up to a few seconds. */
    static Probe probe(String host, int port, String key) {
        Probe p = new Probe();
        Arcade a = new Arcade();
        a.host = host; a.port = port;
        String where = port == 80 ? host : host + ":" + port;
        try {
            JSONObject o;
            try {
                o = call("GET", a.base() + "/auth/hello", null, key);
                if (!"retropie-web".equals(o.optString("app"))) throw new JSONException("not a panel");
                p.uid = o.optString("id", null);
                p.pairing = o.optBoolean("pairing");
                JSONObject dev = o.optJSONObject("device");
                if (key != null && dev != null) p.paired = dev.optBoolean("paired");
            } catch (HttpStatus s) {
                if (s.code != 404) throw s;
                o = call("GET", a.base() + "/auth/appearance", null, null);     // a panel from before /auth/hello
            }
            if (!o.has("name") || !o.has("accent")) throw new JSONException("not a panel");
            p.name = o.optString("name", "Arcade");
            p.accent = o.optString("accent", "#e2483d");
            // the uploaded logo, else an uploaded tab icon; without either the page draws the joystick
            String path = !o.isNull("logo") ? o.optString("logo") : o.optBoolean("customIcon") ? o.optString("icon") : null;
            p.logo = path == null || path.isEmpty() ? null : a.base() + path;
            p.ok = true;
        } catch (UnknownHostException e) {
            p.error = "Couldn’t find " + host + " on this network. Check the address.";
        } catch (ConnectException | SocketTimeoutException e) {
            p.error = "Nothing answered at " + where + ". Check the address, and that the arcade is on and on this network.";
        } catch (JSONException | IOException | RuntimeException e) {
            p.error = "Something answered at " + where + ", but it isn’t a RetroPie-Web panel.";
        }
        return p;
    }

    /** One request to a panel: JSON in (when {@code body} is not null) and out, this device's key (when not null) in
     *  the Authorization header. Anything but 200 throws {@link HttpStatus}, with the panel's {"error"} as message. */
    static JSONObject call(String method, String url, JSONObject body, String key) throws IOException, JSONException {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        try {
            c.setConnectTimeout(2500);
            c.setReadTimeout(4000);
            c.setInstanceFollowRedirects(false);
            c.setRequestMethod(method);
            c.setRequestProperty("Accept", "application/json");
            if (key != null) c.setRequestProperty("Authorization", "Bearer " + key);
            if (body != null) {
                byte[] bytes = body.toString().getBytes(StandardCharsets.UTF_8);
                c.setDoOutput(true);
                c.setRequestProperty("Content-Type", "application/json");
                c.setFixedLengthStreamingMode(bytes.length);
                try (java.io.OutputStream out = c.getOutputStream()) {
                    out.write(bytes);
                }
            }
            int code = c.getResponseCode();
            if (code != 200) {
                String error = null;
                try {
                    InputStream err = c.getErrorStream();
                    if (err != null) error = new JSONObject(read(err)).optString("error", null);
                } catch (IOException | JSONException ignored) {
                }
                throw new HttpStatus(code, error);
            }
            return new JSONObject(read(c.getInputStream()));
        } finally {
            c.disconnect();
        }
    }

    private static String read(InputStream in) throws IOException {
        try (InputStream s = in) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[4096];
            for (int n; (n = s.read(buf)) > 0 && out.size() < 65536; ) out.write(buf, 0, n);
            return out.toString(StandardCharsets.UTF_8.name());
        }
    }
}
