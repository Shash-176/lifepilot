package org.lifepilot.app

import android.app.Application
import android.webkit.RenderProcessGoneDetail
import androidx.compose.ui.test.junit4.createEmptyComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.test.core.app.ApplicationProvider
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.android.controller.ActivityController
import org.robolectric.annotation.Config

/** The laptop's own pages inside the app, when Android or the page itself gives up. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class PagesTest {
    @get:Rule val screen = createEmptyComposeRule()
    private val app get() = ApplicationProvider.getApplicationContext<Application>()
    private lateinit var laptop: Laptop
    private lateinit var page: ActivityController<PagesActivity>

    @Before fun connected() { laptop = Laptop(app) }

    private fun open(shared: String = "") {
        page = Robolectric.buildActivity(PagesActivity::class.java, PagesActivity.intent(app, "/chat", shared)).setup()
    }

    /** Or the other tests' notes stay silent, as they do while you're on this page. */
    @After fun closed() { page.close(); laptop.close() }

    private fun loaded() = shadowOf(page.get().web).lastLoadedUrl.removePrefix(Settings(app).serverUrl)

    @Test fun aPageThatStopsIsSaidSoAndTheAppGoesOn() {
        open()
        val crash = object : RenderProcessGoneDetail() {
            override fun didCrash() = true
            override fun rendererPriorityAtExit() = 0
        }
        val web = page.get().web
        assertTrue("or Android stops the whole app", shadowOf(web).webViewClient.onRenderProcessGone(web, crash))
        screen.onNodeWithText("This page stopped working.").assertExists()
        screen.onNodeWithText("Try again").assertExists()
    }

    @Test fun aPageThatStoppedBeforeItShowedAnythingIsLoadedAgain() {
        open("Dinner on Friday?")
        val first = loaded()
        assertTrue(first, first.startsWith("/chat#"))
        page.recreate()                                    // what Try again does
        assertEquals(first, loaded())
    }

    @Test fun aPageThatWasShownComesBackWhereItWas() {
        open()
        shadowOf(page.get().web).pushEntryToHistory(Settings(app).serverUrl + "/money")
        page.recreate()
        assertEquals("/money", loaded())
    }
}
