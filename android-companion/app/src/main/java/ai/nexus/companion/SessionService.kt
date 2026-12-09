package ai.nexus.companion
import android.app.*
import android.content.Intent
import android.os.IBinder
/** خدمة أمامية أثناء الجلسة: إشعار دائم فيه زر إيقاف فوري — الجلسة ما تشتغل بالخفاء أبداً. */
class SessionService : Service() {
    override fun onBind(i: Intent?): IBinder? = null
    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == "STOP") { NexusAccessibilityService.sessionActive = false; stopSelf(); return START_NOT_STICKY }
        val stop = PendingIntent.getService(this, 0, Intent(this, SessionService::class.java).setAction("STOP"), PendingIntent.FLAG_IMMUTABLE)
        val n = Notification.Builder(this, "nexus_session").setContentTitle("NEXUS يلعب بدلاً منك")
            .setContentText("الجلسة فعّالة — اضغط إيقاف لإنهائها فوراً")
            .setSmallIcon(android.R.drawable.ic_media_play).addAction(android.R.drawable.ic_media_pause, "إيقاف", stop).build()
        createNotificationChannel(NotificationChannel("nexus_session", "جلسات NEXUS", NotificationManager.IMPORTANCE_LOW))
        startForeground(1, n); return START_STICKY
    }
}
