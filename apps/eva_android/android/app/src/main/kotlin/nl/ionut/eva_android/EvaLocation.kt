package nl.ionut.eva_android

import android.Manifest
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.location.Location
import android.location.LocationListener
import android.location.LocationManager
import android.os.Build
import android.os.Looper
import android.util.Log
import org.json.JSONObject
import java.util.concurrent.Executors

/**
 * Nov 23: where you are, for "remind me when I get home", "where did I park" and (only if you ask) a history.
 *
 * Runs inside the hands-free service (WakeService), so there is no second notification: while "Location" is on
 * in the app's menu and Android allowed it, the phone tells your PC where it is every few minutes, or after you
 * moved about 75 m, using the battery-saving network/fused provider. The PC decides what that means (your places,
 * reminders) and may answer with something to say, which is played here.
 */
object EvaLocation {
    private const val TAG = "EVA-location"
    private const val PREFS = "eva_location"
    private const val EVERY_MS = 3 * 60 * 1000L
    private const val MOVED_M = 75f
    private val pool = Executors.newSingleThreadExecutor()
    @Volatile private var listener: LocationListener? = null

    fun wanted(ctx: Context): Boolean =
        ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getBoolean("on", false) && allowed(ctx)

    fun allowed(ctx: Context): Boolean =
        ctx.checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED ||
            ctx.checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION) == PackageManager.PERMISSION_GRANTED

    fun setOn(ctx: Context, on: Boolean) {
        ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putBoolean("on", on).apply()
    }

    fun isOn(ctx: Context): Boolean = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getBoolean("on", false)

    /** Called by WakeService once it is in the foreground with the location type. */
    fun start(svc: WakeService) {
        if (listener != null || !wanted(svc)) return
        val lm = svc.getSystemService(Context.LOCATION_SERVICE) as LocationManager
        val provider = when {
            Build.VERSION.SDK_INT >= 31 && lm.hasProvider(LocationManager.FUSED_PROVIDER) -> LocationManager.FUSED_PROVIDER
            lm.isProviderEnabled(LocationManager.NETWORK_PROVIDER) -> LocationManager.NETWORK_PROVIDER
            else -> LocationManager.GPS_PROVIDER
        }
        val l = LocationListener { loc -> report(svc, loc) }
        try {
            lm.requestLocationUpdates(provider, EVERY_MS, MOVED_M, l, Looper.getMainLooper())
            listener = l
            lm.getLastKnownLocation(provider)?.let { report(svc, it) }
            Log.i(TAG, "location on ($provider)")
        } catch (e: SecurityException) {
            Log.w(TAG, "location not allowed: ${e.message}")
        } catch (e: IllegalArgumentException) {
            Log.w(TAG, "no location provider: ${e.message}")
        }
    }

    fun stop(ctx: Context) {
        val l = listener ?: return
        (ctx.getSystemService(Context.LOCATION_SERVICE) as LocationManager).removeUpdates(l)
        listener = null
    }

    private fun report(svc: WakeService?, loc: Location) {
        val address = EvaLink.address ?: return
        val token = EvaLink.token ?: return
        val body = JSONObject().put("lat", loc.latitude).put("lon", loc.longitude).put("acc", loc.accuracy.toDouble())
            .put("ts", loc.time / 1000.0)
        pool.execute {
            val reply = MessageListener.post(address, token, "/api/phone/location", body) ?: return@execute
            val audio = reply.optString("audio", "")
            if (svc != null && audio.isNotEmpty() && !WakeService.appVisible && !WakeService.overlayOpen) svc.speak(audio)
        }
    }

    // ------------------------------------------------------------------ v2.0.2: arrivals Android watches itself
    private var watching = ""
    private val watched = mutableMapOf<String, PendingIntent>()

    /**
     * The places the PC wants watched (the ones with something to do when you arrive or leave), each with its own
     * saved radius. Android's proximity alerts notice crossing the edge between the 3-minute updates; PlaceAlert
     * tells the PC. Called with every check-in; does nothing when the list didn't change.
     */
    fun watch(ctx: Context, places: org.json.JSONArray?) {
        if (places == null) return
        val sig = places.toString()
        if (sig == watching) return
        if (ctx.checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) != PackageManager.PERMISSION_GRANTED) return
        val lm = ctx.getSystemService(Context.LOCATION_SERVICE) as LocationManager
        val app = ctx.applicationContext
        synchronized(watched) {
            for (pi in watched.values) {
                try { lm.removeProximityAlert(pi) } catch (_: Exception) { }
            }
            watched.clear()
            for (i in 0 until places.length()) {
                val p = places.optJSONObject(i) ?: continue
                val name = p.optString("name")
                val radius = p.optDouble("radius", 0.0).toFloat()
                if (name.isEmpty() || radius <= 0f) continue
                val intent = Intent(app, PlaceAlert::class.java)
                    .setAction("nl.ionut.eva_android.PLACE.$name")
                    .putExtra("place", name)
                var flags = PendingIntent.FLAG_UPDATE_CURRENT
                if (Build.VERSION.SDK_INT >= 31) flags = flags or PendingIntent.FLAG_MUTABLE   // Android adds "entering"
                val pi = PendingIntent.getBroadcast(app, name.hashCode(), intent, flags)
                try {
                    lm.addProximityAlert(p.getDouble("lat"), p.getDouble("lon"), radius, -1L, pi)
                    watched[name] = pi
                } catch (e: SecurityException) {
                    Log.w(TAG, "can't watch $name: ${e.message}")
                }
            }
        }
        watching = sig
        Log.i(TAG, "watching ${watched.size} place(s) for arrivals")
    }

    /**
     * v2.0 (Nov 29): one precise fix right now, because he asked where he is. The regular updates use Android's
     * battery-saving quality, which indoors is Wi-Fi and cell towers, often 100 to 200 m off. This asks once for
     * GPS quality (up to 20 s), then reports it like any other fix. The PC waits a few seconds for it.
     */
    fun precise(ctx: Context): Map<String, Any> {
        if (ctx.checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) != PackageManager.PERMISSION_GRANTED) {
            return mapOf("ok" to false, "error" to "precise location isn't allowed for E.V.A. on the phone")
        }
        val lm = ctx.getSystemService(Context.LOCATION_SERVICE) as LocationManager
        return try {
            when {
                Build.VERSION.SDK_INT >= 31 -> {
                    val provider = if (lm.hasProvider(LocationManager.FUSED_PROVIDER)) LocationManager.FUSED_PROVIDER
                                   else LocationManager.GPS_PROVIDER
                    val req = android.location.LocationRequest.Builder(0L)
                        .setQuality(android.location.LocationRequest.QUALITY_HIGH_ACCURACY)
                        .setDurationMillis(20_000L)
                        .build()
                    lm.getCurrentLocation(provider, req, null, pool) { loc -> if (loc != null) report(null, loc) }
                }
                Build.VERSION.SDK_INT >= 30 ->
                    lm.getCurrentLocation(LocationManager.GPS_PROVIDER, null, pool) { loc -> if (loc != null) report(null, loc) }
                else -> {
                    @Suppress("DEPRECATION")
                    lm.requestSingleUpdate(LocationManager.GPS_PROVIDER, { loc: Location -> report(null, loc) },
                                           Looper.getMainLooper())
                }
            }
            mapOf("ok" to true)
        } catch (e: SecurityException) {
            mapOf("ok" to false, "error" to "location isn't allowed: ${e.message}")
        } catch (e: IllegalArgumentException) {
            mapOf("ok" to false, "error" to "no GPS on this phone: ${e.message}")
        }
    }
}
