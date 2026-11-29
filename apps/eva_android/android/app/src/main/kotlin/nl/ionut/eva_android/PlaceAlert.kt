package nl.ionut.eva_android

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.location.LocationManager
import android.util.Log
import org.json.JSONObject

/**
 * v2.0.2 (Nov 29): Android noticed the phone entered or left one of the places EvaLocation.watch registered. The
 * PC runs what you asked for there (read the shopping list at the shop), texts it to you on Telegram, and answers
 * with audio, played here unless E.V.A. is on screen. Needs Hands-free on (the link to the PC lives in it).
 */
class PlaceAlert : BroadcastReceiver() {
    override fun onReceive(ctx: Context, intent: Intent) {
        val place = intent.getStringExtra("place") ?: return
        val entering = intent.getBooleanExtra(LocationManager.KEY_PROXIMITY_ENTERING, false)
        val address = EvaLink.address ?: return
        val token = EvaLink.token ?: return
        val pending = goAsync()
        Thread {
            try {
                val body = JSONObject().put("place", place).put("entering", entering)
                val reply = MessageListener.post(address, token, "/api/phone/place", body)
                val audio = reply?.optString("audio", "") ?: ""
                val svc = WakeService.instance
                if (svc != null && audio.isNotEmpty() && !WakeService.appVisible && !WakeService.overlayOpen) {
                    svc.speak(audio)
                }
            } catch (e: Exception) {
                Log.w("EVA", "place alert for $place: ${e.message}")
            } finally {
                pending.finish()
            }
        }.start()
    }
}
