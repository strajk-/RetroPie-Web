package io.github.strajk.retropieweb;

import android.content.Context;
import android.net.nsd.NsdManager;
import android.net.nsd.NsdServiceInfo;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;

import java.net.Inet4Address;
import java.net.InetAddress;
import java.util.ArrayDeque;
import java.util.List;

/** Finds RetroPie-Web arcades on the network: they announce _retropie-web._tcp through Avahi
 *  (pi/etc/avahi/services/retropie-web.service). Android's own discovery service does the listening; each find is
 *  resolved to an address and a port, one at a time (older Android allows no more), and handed on. */
final class Discovery {

    interface Found {
        void found(String host, int port);
    }

    static final String TYPE = "_retropie-web._tcp";

    private final NsdManager nsd;
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final ArrayDeque<NsdServiceInfo> queue = new ArrayDeque<>();
    private NsdManager.DiscoveryListener listening;
    private boolean resolving;
    private Found found;

    Discovery(Context context) {
        nsd = (NsdManager) context.getSystemService(Context.NSD_SERVICE);
    }

    void start(Found found) {
        stop();
        this.found = found;
        listening = new NsdManager.DiscoveryListener() {
            @Override public void onServiceFound(NsdServiceInfo info) { ui.post(() -> { queue.add(info); next(); }); }
            @Override public void onServiceLost(NsdServiceInfo info) { }   // offline shows from the regular checks
            @Override public void onDiscoveryStarted(String type) { }
            @Override public void onDiscoveryStopped(String type) { }
            @Override public void onStartDiscoveryFailed(String type, int error) { ui.post(() -> listening = null); }
            @Override public void onStopDiscoveryFailed(String type, int error) { }
        };
        try {
            nsd.discoverServices(TYPE, NsdManager.PROTOCOL_DNS_SD, listening);
        } catch (RuntimeException e) {
            listening = null;
        }
    }

    void stop() {
        if (listening != null) {
            try {
                nsd.stopServiceDiscovery(listening);
            } catch (RuntimeException ignored) {
            }
        }
        listening = null;
        queue.clear();
        found = null;
    }

    @SuppressWarnings("deprecation")       // resolveService: still the one way on Android 7 to 13
    private void next() {
        if (resolving || queue.isEmpty() || found == null) return;
        resolving = true;
        NsdServiceInfo info = queue.poll();
        nsd.resolveService(info, new NsdManager.ResolveListener() {
            @Override
            public void onServiceResolved(NsdServiceInfo s) {
                String host = address(s);
                int port = s.getPort();
                ui.post(() -> {
                    resolving = false;
                    if (host != null && found != null) found.found(host, port);
                    next();
                });
            }

            @Override
            public void onResolveFailed(NsdServiceInfo s, int error) {
                ui.post(() -> { resolving = false; next(); });
            }
        });
    }

    /** The arcade's address, IPv4 if it has one (an IPv6 link-local address needs its interface to be usable). */
    @SuppressWarnings("deprecation")
    private static String address(NsdServiceInfo s) {
        InetAddress best = null;
        if (Build.VERSION.SDK_INT >= 34) {
            List<InetAddress> all = s.getHostAddresses();
            for (InetAddress a : all) if (a instanceof Inet4Address) { best = a; break; }
            if (best == null && !all.isEmpty()) best = all.get(0);
        } else {
            best = s.getHost();
        }
        if (best == null) return null;
        String h = best.getHostAddress();
        int zone = h == null ? -1 : h.indexOf('%');
        return zone >= 0 ? h.substring(0, zone) : h;
    }
}
