package org.lifepilot.app

import android.annotation.SuppressLint
import android.app.PendingIntent
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.Context
import android.os.Build
import android.service.quicksettings.Tile
import android.service.quicksettings.TileService
import android.widget.RemoteViews

private fun talk(context: Context, code: Int): PendingIntent = PendingIntent.getActivity(context, code, MainActivity.talk(context),
    PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)

/** The Talk button in the quick settings panel. While a talk is open, it ends it. */
class TalkTile : TileService() {
    override fun onStartListening() {
        val tile = qsTile ?: return
        val open = Line.view.value.open
        tile.state = if (open) Tile.STATE_ACTIVE else Tile.STATE_INACTIVE
        tile.subtitle = if (open) "Tap to end" else "Tap to talk"
        tile.updateTile()
    }

    @SuppressLint("StartActivityAndCollapseDeprecated")
    override fun onClick() {
        if (Line.view.value.open) { TalkService.end(); return onStartListening() }
        if (Build.VERSION.SDK_INT >= 34) startActivityAndCollapse(talk(this, 21))
        else @Suppress("DEPRECATION") startActivityAndCollapse(MainActivity.talk(this))
    }
}

/** The Talk button on the home screen. */
class TalkWidget : AppWidgetProvider() {
    override fun onUpdate(context: Context, manager: AppWidgetManager, ids: IntArray) {
        val views = RemoteViews(context.packageName, R.layout.talk_widget)
        views.setOnClickPendingIntent(R.id.talk, talk(context, 22))
        manager.updateAppWidget(ids, views)
    }
}
