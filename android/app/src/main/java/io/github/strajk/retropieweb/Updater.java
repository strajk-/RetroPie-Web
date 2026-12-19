package io.github.strajk.retropieweb;

import android.content.Context;
import android.content.Intent;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Updates of the app itself. Every panel release on GitHub carries the app as RetroPie-Web-App-<version>.apk; the
 *  app looks at the latest release when it starts (and when it comes back after an hour), and the start page offers
 *  a newer one. Its version dialog lists every app version the releases carry, to go to any of them: Android takes
 *  an APK over the same or a lower build number, and the build number is the version's first number, so all 1.x.y
 *  versions can be installed over each other, and nothing below 2.0.0 over a 2.x (allowed()).
 *  Only when asked: the APK is downloaded, checked against the SHA-256 GitHub publishes for it, and handed to
 *  Android's package installer, which asks to confirm and only takes it when it is signed with this app's own key.
 *  The release notes' "## App <version>" section is what changed. */
final class Updater {

    static final class Release {
        String version, url, sha256, notes, page, date;     // date: when the version was first released (ISO 8601)
        long size;
    }

    private static final Pattern APK = Pattern.compile("RetroPie-Web-App-(\\d+)\\.(\\d+)\\.(\\d+)\\.apk");

    /** The latest release when it carries an app newer than this one, else null. Blocks: on a worker thread. */
    static Release check() throws IOException, JSONException {
        Release r = apk(new JSONObject(get(BuildConfig.RELEASES_URL + "/latest")));
        return r != null && compare(r.version, BuildConfig.VERSION_NAME) > 0 ? r : null;
    }

    /** Every app version the releases carry, newest first, each once: its download from the newest release that
     *  has it, its date and changes from the release it first came with. Blocks: on a worker thread. */
    static List<Release> history() throws IOException, JSONException {
        JSONArray list = new JSONArray(get(BuildConfig.RELEASES_URL + "?per_page=100"));
        Map<String, Release> seen = new HashMap<>();
        for (int i = 0; i < list.length(); i++) {             // GitHub lists the newest release first
            JSONObject o = list.getJSONObject(i);
            if (o.optBoolean("draft") || o.optBoolean("prerelease")) continue;
            Release r = apk(o);
            if (r == null) continue;
            Release known = seen.get(r.version);
            if (known == null) { seen.put(r.version, r); continue; }
            known.date = r.date;                              // an older release with the same app: it came with that one
            if (!r.notes.isEmpty()) known.notes = r.notes;
        }
        List<Release> out = new ArrayList<>(seen.values());
        Collections.sort(out, (a, b) -> compare(b.version, a.version));
        return out;
    }

    /** Whether this version can be installed over the one installed: the same first number or a higher one. */
    static boolean allowed(String version) {
        return parse(version.split("\\.")[0]) >= parse(BuildConfig.VERSION_NAME.split("\\.")[0]);
    }

    /** The app in one release, or null when it carries none. */
    private static Release apk(JSONObject o) {
        JSONArray assets = o.optJSONArray("assets");
        if (assets == null) return null;
        for (int i = 0; i < assets.length(); i++) {
            JSONObject a = assets.optJSONObject(i);
            Matcher m = a == null ? null : APK.matcher(a.optString("name"));
            if (m == null || !m.matches() || a.optString("browser_download_url").isEmpty()) continue;
            Release r = new Release();
            r.version = m.group(1) + "." + m.group(2) + "." + m.group(3);
            r.url = a.optString("browser_download_url");
            String d = a.optString("digest", "");
            r.sha256 = d.startsWith("sha256:") ? d.substring(7).toLowerCase(Locale.ROOT) : null;
            r.size = a.optLong("size");
            r.page = o.optString("html_url", null);
            r.date = o.optString("published_at", "");
            r.notes = appNotes(o.optString("body", ""));
            return r;
        }
        return null;
    }

    /** A GitHub answer (the release list can be large: up to 4 MB here). A connection that breaks off is tried once
     *  more before it counts as a failure; an answer from GitHub that isn't a list (an error, a limit) is not. */
    private static String get(String url) throws IOException {
        try {
            return getOnce(url);
        } catch (Answered e) {
            throw e;
        } catch (IOException e) {
            try {
                Thread.sleep(800);
            } catch (InterruptedException stop) {
                Thread.currentThread().interrupt();
                throw e;
            }
            return getOnce(url);
        }
    }

    private static final class Answered extends IOException {
        Answered(int code) {
            super("GitHub answered " + code);
        }
    }

    private static String getOnce(String url) throws IOException {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        try {
            c.setConnectTimeout(5000);
            c.setReadTimeout(10000);
            c.setRequestProperty("Accept", "application/vnd.github+json");
            if (c.getResponseCode() != 200) throw new Answered(c.getResponseCode());
            try (InputStream in = c.getInputStream()) {
                java.io.ByteArrayOutputStream out = new java.io.ByteArrayOutputStream();
                byte[] buf = new byte[16 * 1024];
                for (int n; (n = in.read(buf)) > 0; ) {
                    out.write(buf, 0, n);
                    if (out.size() > 4 << 20) throw new IOException("the answer is too large");
                }
                return out.toString("UTF-8");
            }
        } finally {
            c.disconnect();
        }
    }

    static int compare(String a, String b) {
        String[] x = a.split("\\."), y = b.split("\\.");
        for (int i = 0; i < 3; i++) {
            int p = i < x.length ? parse(x[i]) : 0, q = i < y.length ? parse(y[i]) : 0;
            if (p != q) return Integer.compare(p, q);
        }
        return 0;
    }

    private static int parse(String s) {
        try {
            return Integer.parseInt(s.replaceAll("[^0-9].*", ""));
        } catch (NumberFormatException e) {
            return 0;
        }
    }

    /** What changed in the app: the release notes' section under a heading that starts with "App" (## App 1.0.1),
     *  as plain text: list items become "• ", links their text. Empty when there is no such section. */
    static String appNotes(String body) {
        StringBuilder out = new StringBuilder();
        int level = 0;
        for (String line : body.replace("\r", "").split("\n")) {
            Matcher h = Pattern.compile("^(#{1,6})\\s+(.*)$").matcher(line.trim());
            if (h.matches()) {
                if (level > 0 && h.group(1).length() <= level) break;
                if (level == 0 && h.group(2).toLowerCase(Locale.ROOT).startsWith("app")) level = h.group(1).length();
                continue;
            }
            if (level == 0) continue;
            String t = line.replaceAll("\\[([^\\]]*)\\]\\([^)]*\\)", "$1").replace("**", "").replace("`", "");
            t = t.replaceFirst("^(\\s*)[-*+]\\s+", "$1• ");
            out.append(t).append('\n');
        }
        String s = out.toString().trim();
        return s.length() > 2000 ? s.substring(0, 2000) + "…" : s;
    }

    interface Progress {
        void at(long done, long total);
    }

    /** Downloads the APK into the app's cache, reporting the bytes so far (about five times a second), and checks
     *  its SHA-256. Blocks. */
    static File download(Context context, Release r, Progress progress, java.util.concurrent.atomic.AtomicBoolean stop)
            throws IOException {
        File dir = new File(context.getCacheDir(), "update");
        if (!dir.isDirectory() && !dir.mkdirs()) throw new IOException("no room for the download");
        File f = new File(dir, "RetroPie-Web-App-" + r.version + ".apk");
        HttpURLConnection c = (HttpURLConnection) new URL(r.url).openConnection();
        c.setConnectTimeout(10000);
        c.setReadTimeout(20000);
        c.setInstanceFollowRedirects(true);          // GitHub sends the file from another address
        try {
            if (c.getResponseCode() != 200) throw new IOException("the download answered " + c.getResponseCode());
            long total = c.getContentLengthLong() > 0 ? c.getContentLengthLong() : r.size;
            MessageDigest sha;
            try {
                sha = MessageDigest.getInstance("SHA-256");
            } catch (java.security.NoSuchAlgorithmException e) {
                throw new IOException(e);
            }
            try (InputStream in = c.getInputStream(); OutputStream out = new FileOutputStream(f)) {
                byte[] buf = new byte[64 * 1024];
                long done = 0, shown = 0;
                for (int n; (n = in.read(buf)) > 0; ) {
                    if (stop.get()) throw new IOException("stopped");
                    out.write(buf, 0, n);
                    sha.update(buf, 0, n);
                    done += n;
                    long now = android.os.SystemClock.elapsedRealtime();
                    if (now - shown >= 200) { shown = now; progress.at(done, total); }
                }
                progress.at(done, total);
            }
            if (r.sha256 != null) {
                StringBuilder hex = new StringBuilder();
                for (byte b : sha.digest()) hex.append(String.format(Locale.ROOT, "%02x", b));
                if (!hex.toString().equals(r.sha256)) {
                    f.delete();
                    throw new IOException("the download is not the file the release lists (its checksum differs)");
                }
            }
            return f;
        } finally {
            c.disconnect();
        }
    }

    /** Hands the APK to Android's own install screens: they ask to confirm, install it (closing this app) and end on
     *  "App installed" with an Open button, which starts the new version. The app can't start itself again after an
     *  update: Android doesn't let an app come to the front from the background (Android 10 and newer). */
    @SuppressWarnings("deprecation")       // ACTION_INSTALL_PACKAGE: still Android's way to show its own install screens
    static void install(android.app.Activity activity, File apk) {
        activity.startActivity(new Intent(Intent.ACTION_INSTALL_PACKAGE)
                .setData(ApkProvider.uri(activity, apk))
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION));
    }

    private Updater() {
    }
}
