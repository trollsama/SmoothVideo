package org.smoothvideo.android

import android.app.Activity
import android.content.Intent
import android.content.pm.ActivityInfo
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.view.SurfaceHolder
import android.view.SurfaceView
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Slider
import androidx.compose.material3.SliderDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableDoubleStateOf
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import kotlinx.coroutines.delay
import kotlin.math.roundToInt

class MainActivity : ComponentActivity() {

    private lateinit var playerController: MpvPlayerController
    private var incomingVideoUri by mutableStateOf<Uri?>(null)
    private var maxDisplayHz by mutableIntStateOf(60)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        WindowCompat.setDecorFitsSystemWindows(window, false)
        hideSystemBars()

        playerController = MpvPlayerController(this)
        maxDisplayHz = unlockHighRefreshRate(preferMaxHz = true)

        if (intent?.action == Intent.ACTION_VIEW && intent?.data != null) {
            incomingVideoUri = intent.data
        }

        setContent {
            MaterialTheme(
                colorScheme = darkColorScheme(
                    primary = Color(0xFF2563EB),
                    background = Color(0xFF090C10),
                    surface = Color(0xFF111621),
                )
            ) {
                SmoothVideoAndroidScreen(
                    controller = playerController,
                    maxHz = maxDisplayHz,
                    externalUri = incomingVideoUri,
                    onRequestDisplayMode = { preferMax ->
                        maxDisplayHz = unlockHighRefreshRate(preferMax)
                    },
                    onToggleSystemBars = { visible ->
                        if (visible) showSystemBars() else hideSystemBars()
                    },
                    onRotateScreen = { toggleOrientation() },
                )
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        if (intent.action == Intent.ACTION_VIEW && intent.data != null) {
            incomingVideoUri = intent.data
        }
    }

    override fun onPause() {
        super.onPause()
        if (::playerController.isInitialized) {
            playerController.setPaused(true)
        }
    }

    override fun onDestroy() {
        if (::playerController.isInitialized) {
            playerController.destroy()
        }
        super.onDestroy()
    }

    @Suppress("DEPRECATION")
    private fun unlockHighRefreshRate(preferMaxHz: Boolean): Int {
        val disp = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            display
        } else {
            windowManager.defaultDisplay
        } ?: return 60

        val modes = disp.supportedModes
        val current = disp.mode
        val sameResModes = modes.filter {
            it.physicalWidth == current.physicalWidth && it.physicalHeight == current.physicalHeight
        }.ifEmpty { modes.toList() }

        val bestMax = sameResModes.maxByOrNull { it.refreshRate } ?: current
        val chosen = if (preferMaxHz) {
            bestMax
        } else {
            sameResModes.minByOrNull { kotlin.math.abs(it.refreshRate - 60f) } ?: bestMax
        }

        val params = window.attributes
        if (params.preferredDisplayModeId != chosen.modeId) {
            params.preferredDisplayModeId = chosen.modeId
            window.attributes = params
        }
        return bestMax.refreshRate.roundToInt().coerceAtLeast(60)
    }

    private fun toggleOrientation() {
        val current = resources.configuration.orientation
        requestedOrientation = if (current == android.content.res.Configuration.ORIENTATION_LANDSCAPE) {
            ActivityInfo.SCREEN_ORIENTATION_SENSOR_PORTRAIT
        } else {
            ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
        }
    }

    private fun hideSystemBars() {
        val controller = WindowInsetsControllerCompat(window, window.decorView)
        controller.systemBarsBehavior =
            WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
        controller.hide(WindowInsetsCompat.Type.systemBars())
    }

    private fun showSystemBars() {
        val controller = WindowInsetsControllerCompat(window, window.decorView)
        controller.show(WindowInsetsCompat.Type.systemBars())
    }
}

private fun formatTimestamp(seconds: Double): String {
    if (seconds.isNaN() || seconds < 0.0) return "00:00"
    val total = seconds.toLong()
    val hrs = total / 3600
    val mins = (total % 3600) / 60
    val secs = total % 60
    return if (hrs > 0) {
        "%02d:%02d:%02d".format(hrs, mins, secs)
    } else {
        "%02d:%02d".format(mins, secs)
    }
}

@Composable
fun SmoothVideoAndroidScreen(
    controller: MpvPlayerController,
    maxHz: Int,
    externalUri: Uri?,
    onRequestDisplayMode: (Boolean) -> Unit,
    onToggleSystemBars: (Boolean) -> Unit,
    onRotateScreen: () -> Unit,
) {
    val context = LocalContext.current
    var hasMedia by remember { mutableStateOf(false) }
    var mediaTitle by remember { mutableStateOf("Tap Open to play MP4 / MKV") }
    var controlsVisible by remember { mutableStateOf(true) }
    var lastInteractionTick by remember { mutableIntStateOf(0) }

    var interpId by remember { mutableStateOf(controller.currentInterpId) }
    var upscaleId by remember { mutableStateOf(controller.currentUpscaleId) }
    var demoEnabled by remember { mutableStateOf(controller.demoSplitEnabled) }
    var statsEnabled by remember { mutableStateOf(false) }
    var toastMessage by remember { mutableStateOf<String?>(null) }

    var telemetry by remember { mutableStateOf(PlaybackTelemetry(displayHz = maxHz.toDouble())) }
    var isScrubbing by remember { mutableStateOf(false) }
    var scrubRatio by remember { mutableFloatStateOf(0f) }
    var lastSeekHint by remember { mutableStateOf<String?>(null) }

    val openDocLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.OpenDocument()
    ) { uri: Uri? ->
        if (uri != null) {
            try {
                context.contentResolver.takePersistableUriPermission(
                    uri,
                    Intent.FLAG_GRANT_READ_URI_PERMISSION
                )
            } catch (_: Throwable) {
            }
            try {
                val title = controller.openUri(context, uri)
                mediaTitle = title
                hasMedia = true
                lastInteractionTick++
                toastMessage = "Playing: $title"
            } catch (e: Throwable) {
                toastMessage = "Error: ${e.message}"
            }
        }
    }

    LaunchedEffect(externalUri) {
        if (externalUri != null) {
            try {
                val title = controller.openUri(context, externalUri)
                mediaTitle = title
                hasMedia = true
                toastMessage = "Playing: $title"
            } catch (e: Throwable) {
                toastMessage = "Error: ${e.message}"
            }
        }
    }

    // Periodic 150ms telemetry poll
    LaunchedEffect(maxHz) {
        while (true) {
            telemetry = controller.pollTelemetry(maxHz.toDouble())
            delay(150)
        }
    }

    // Auto-clear toast message
    LaunchedEffect(toastMessage) {
        if (toastMessage != null) {
            delay(1800)
            toastMessage = null
        }
    }

    // Auto-clear double-tap seek indicator
    LaunchedEffect(lastSeekHint) {
        if (lastSeekHint != null) {
            delay(750)
            lastSeekHint = null
        }
    }

    // Auto-hide touch chrome after 3.5s while playing
    LaunchedEffect(controlsVisible, lastInteractionTick, telemetry.paused, hasMedia) {
        onToggleSystemBars(controlsVisible && !hasMedia)
        if (controlsVisible && hasMedia && !telemetry.paused && !isScrubbing) {
            delay(3500)
            controlsVisible = false
            onToggleSystemBars(false)
        }
    }

    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(Color.Black)
    ) {
        // Native Android SurfaceView bound directly to libmpv OpenGL ES / MediaCodec
        AndroidView(
            modifier = Modifier
                .fillMaxSize()
                .pointerInput(hasMedia) {
                    detectTapGestures(
                        onTap = {
                            controlsVisible = !controlsVisible
                            lastInteractionTick++
                        },
                        onDoubleTap = { offset ->
                            if (!hasMedia) return@detectTapGestures
                            val w = size.width.toFloat().coerceAtLeast(1f)
                            when {
                                offset.x < w * 0.32f -> {
                                    controller.seekRelative(-5.0)
                                    lastSeekHint = "⏪ -5s"
                                }
                                offset.x > w * 0.68f -> {
                                    controller.seekRelative(5.0)
                                    lastSeekHint = "+5s ⏩"
                                }
                                else -> {
                                    controller.togglePlayPause()
                                }
                            }
                            lastInteractionTick++
                        }
                    )
                },
            factory = { ctx ->
                SurfaceView(ctx).apply {
                    holder.addCallback(object : SurfaceHolder.Callback {
                        override fun surfaceCreated(h: SurfaceHolder) {
                            val frame = h.surfaceFrame
                            controller.attachSurface(h.surface, frame.width(), frame.height())
                        }

                        override fun surfaceChanged(h: SurfaceHolder, format: Int, width: Int, height: Int) {
                            controller.updateSurfaceSize(width, height)
                        }

                        override fun surfaceDestroyed(h: SurfaceHolder) {
                            controller.detachSurface()
                        }
                    })
                }
            }
        )

        // Idle prompt when no file is loaded yet
        if (!hasMedia) {
            Column(
                modifier = Modifier.align(Alignment.Center),
                horizontalAlignment = Alignment.CenterHorizontally
            ) {
                Text(
                    text = "SmoothVideo",
                    color = Color(0xFFF8FAFC),
                    fontSize = 24.sp,
                    fontWeight = FontWeight.Bold
                )
                Spacer(modifier = Modifier.height(6.dp))
                Text(
                    text = "60fps / ${maxHz}Hz VSync • Snapdragon SGSR & Anime4K",
                    color = Color(0xFF94A3B8),
                    fontSize = 13.sp
                )
                Spacer(modifier = Modifier.height(16.dp))
                Button(
                    onClick = {
                        openDocLauncher.launch(
                            arrayOf("video/*", "application/x-matroska", "application/octet-stream")
                        )
                    },
                    colors = ButtonDefaults.buttonColors(containerColor = Color(0xFF2563EB)),
                    shape = RoundedCornerShape(8.dp)
                ) {
                    Text("Open MP4 / MKV Video", color = Color.White, fontWeight = FontWeight.SemiBold)
                }
            }
        }

        // SVP Split-Screen Demo Top Center Banner
        if (demoEnabled) {
            val activeUp = MpvPlayerController.UPSCALE_PRESETS.firstOrNull { it.id == upscaleId }
            val rightLabel = if (activeUp != null && activeUp.id != "off") activeUp.shortLabel.uppercase() else "ENHANCED"
            Box(
                modifier = Modifier
                    .align(Alignment.TopCenter)
                    .statusBarsPadding()
                    .padding(top = if (controlsVisible) 52.dp else 10.dp)
                    .background(Color(0xCC0D131F), RoundedCornerShape(6.dp))
                    .border(1.dp, Color(0xFF334155), RoundedCornerShape(6.dp))
                    .padding(horizontal = 12.dp, vertical = 4.dp)
            ) {
                Text(
                    text = "◄ ORIGINAL   |   $rightLabel ►",
                    color = Color(0xFF38BDF8),
                    fontSize = 12.sp,
                    fontWeight = FontWeight.Bold
                )
            }
        }

        // Live GPU FPS / Stats Overlay Card (Top-Left)
        if (statsEnabled) {
            val activeInterp = MpvPlayerController.INTERP_PRESETS.firstOrNull { it.id == interpId }
                ?: MpvPlayerController.INTERP_PRESETS[4]
            val activeUp = MpvPlayerController.UPSCALE_PRESETS.firstOrNull { it.id == upscaleId }
                ?: MpvPlayerController.UPSCALE_PRESETS[0]

            Column(
                modifier = Modifier
                    .align(Alignment.TopStart)
                    .statusBarsPadding()
                    .padding(start = 12.dp, top = if (controlsVisible) 54.dp else 12.dp)
                    .background(Color(0xD80F141C), RoundedCornerShape(8.dp))
                    .border(1.dp, Color(0xFF334155), RoundedCornerShape(8.dp))
                    .padding(horizontal = 12.dp, vertical = 9.dp)
            ) {
                Text(
                    text = "${activeInterp.shortLabel(maxHz).uppercase()}  |  UPSCALE: ${activeUp.shortLabel.uppercase()}",
                    color = Color(0xFF34D399),
                    fontFamily = FontFamily.Monospace,
                    fontWeight = FontWeight.Bold,
                    fontSize = 12.sp
                )
                Spacer(modifier = Modifier.height(3.dp))
                StatsRow("Output FPS", "%.2f FPS (tscale=%s)".format(telemetry.outputFps, telemetry.tscale), Color(0xFF38BDF8))
                StatsRow("Upscaler  ", activeUp.dropdownLabel.removePrefix("Upscale: "), Color(0xFFFBBF24))
                val res = if (telemetry.width > 0) "${telemetry.width}x${telemetry.height} ${telemetry.videoCodec}" else "No Video"
                StatsRow("Source    ", "%.3f FPS (%s)".format(telemetry.sourceFps, res))
                StatsRow("GPU / Dec ", "vo=${telemetry.vo} (gles)  hwdec=${telemetry.hwdec}")
                StatsRow("Sync / Hz ", "${telemetry.videoSync} (Panel: %.1f Hz)".format(telemetry.displayHz))
                StatsRow("A-V Sync  ", "%+.1f ms   Dropped: %d".format(telemetry.avSyncMs, telemetry.droppedFrames))
            }
        }

        // Toast notification (Top-Right)
        toastMessage?.let { msg ->
            Box(
                modifier = Modifier
                    .align(Alignment.TopEnd)
                    .statusBarsPadding()
                    .padding(top = if (controlsVisible) 54.dp else 12.dp, end = 14.dp)
                    .background(Color(0xD8111621), RoundedCornerShape(6.dp))
                    .border(1.dp, Color(0xFF334155), RoundedCornerShape(6.dp))
                    .padding(horizontal = 12.dp, vertical = 6.dp)
            ) {
                Text(text = msg, color = Color(0xFFF8FAFC), fontSize = 12.sp, fontWeight = FontWeight.SemiBold)
            }
        }

        // Double-tap seek badge
        lastSeekHint?.let { hint ->
            Box(
                modifier = Modifier
                    .align(Alignment.Center)
                    .background(Color(0xCC0F172A), RoundedCornerShape(10.dp))
                    .padding(horizontal = 18.dp, vertical = 10.dp)
            ) {
                Text(text = hint, color = Color.White, fontSize = 18.sp, fontWeight = FontWeight.Bold)
            }
        }

        // Top Bar (Title + Rotate + Demo + Stats)
        AnimatedVisibility(
            visible = controlsVisible,
            enter = fadeIn(),
            exit = fadeOut(),
            modifier = Modifier.align(Alignment.TopCenter)
        ) {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .background(Color(0xCC0D121B))
                    .statusBarsPadding()
                    .padding(horizontal = 12.dp, vertical = 7.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(
                    text = mediaTitle,
                    color = Color(0xFFE2E8F0),
                    fontSize = 13.sp,
                    fontWeight = FontWeight.SemiBold,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f)
                )
                Spacer(modifier = Modifier.width(8.dp))
                CompactPillButton(
                    text = if (demoEnabled) "Demo: ON" else "Demo: OFF",
                    bgColor = if (demoEnabled) Color(0xFF4338CA) else Color(0xFF1E293B),
                    borderColor = if (demoEnabled) Color(0xFF818CF8) else Color(0xFF475569),
                    onClick = {
                        demoEnabled = !demoEnabled
                        controller.setDemoSplit(demoEnabled)
                        toastMessage = if (demoEnabled) "SVP Split Demo: ON" else "SVP Split Demo: OFF"
                        lastInteractionTick++
                    }
                )
                Spacer(modifier = Modifier.width(6.dp))
                CompactPillButton(
                    text = if (statsEnabled) "Stats: ON" else "Stats: OFF",
                    bgColor = if (statsEnabled) Color(0xFF0369A1) else Color(0xFF1E293B),
                    borderColor = if (statsEnabled) Color(0xFF38BDF8) else Color(0xFF475569),
                    onClick = {
                        statsEnabled = !statsEnabled
                        lastInteractionTick++
                    }
                )
                Spacer(modifier = Modifier.width(6.dp))
                CompactPillButton(
                    text = "Rotate",
                    bgColor = Color(0xFF1E293B),
                    borderColor = Color(0xFF475569),
                    onClick = {
                        onRotateScreen()
                        lastInteractionTick++
                    }
                )
            }
        }

        // Bottom Control Bar (Seek Slider + Open, Play/Pause, Interp Dropdown, Upscale Dropdown)
        AnimatedVisibility(
            visible = controlsVisible,
            enter = fadeIn(),
            exit = fadeOut(),
            modifier = Modifier.align(Alignment.BottomCenter)
        ) {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .background(Color(0xE6111621))
                    .navigationBarsPadding()
                    .padding(horizontal = 12.dp, vertical = 8.dp)
            ) {
                // Row 1: Timestamps + Seek bar
                val dispPos = if (isScrubbing && telemetry.durationSec > 0.0) {
                    scrubRatio.toDouble() * telemetry.durationSec
                } else {
                    telemetry.positionSec
                }
                val sliderVal = if (isScrubbing) {
                    scrubRatio
                } else if (telemetry.durationSec > 0.0) {
                    (telemetry.positionSec / telemetry.durationSec).toFloat().coerceIn(0f, 1f)
                } else {
                    0f
                }

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        text = formatTimestamp(dispPos),
                        color = Color(0xFFCBD5E1),
                        fontFamily = FontFamily.Monospace,
                        fontSize = 12.sp,
                        fontWeight = FontWeight.SemiBold
                    )
                    Slider(
                        value = sliderVal,
                        enabled = hasMedia && telemetry.durationSec > 0.0,
                        onValueChange = { ratio ->
                            isScrubbing = true
                            scrubRatio = ratio
                            controller.seekAbsolute(ratio.toDouble() * telemetry.durationSec)
                            lastInteractionTick++
                        },
                        onValueChangeFinished = {
                            isScrubbing = false
                            lastInteractionTick++
                        },
                        colors = SliderDefaults.colors(
                            thumbColor = Color.White,
                            activeTrackColor = Color(0xFF3B82F6),
                            inactiveTrackColor = Color(0xFF1E293B),
                        ),
                        modifier = Modifier
                            .weight(1f)
                            .padding(horizontal = 10.dp)
                            .height(26.dp)
                    )
                    Text(
                        text = formatTimestamp(telemetry.durationSec),
                        color = Color(0xFFCBD5E1),
                        fontFamily = FontFamily.Monospace,
                        fontSize = 12.sp,
                        fontWeight = FontWeight.SemiBold
                    )
                }

                Spacer(modifier = Modifier.height(4.dp))

                // Row 2: Transport + Independent FPS & Snapdragon Upscale Dropdowns
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .horizontalScroll(rememberScrollState()),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    CompactPillButton(
                        text = "Open File",
                        bgColor = Color(0xFF1E293B),
                        borderColor = Color(0xFF334155),
                        onClick = {
                            openDocLauncher.launch(
                                arrayOf("video/*", "application/x-matroska", "application/octet-stream")
                            )
                            lastInteractionTick++
                        }
                    )

                    CompactPillButton(
                        text = if (telemetry.paused || !hasMedia) "Play" else "Pause",
                        bgColor = Color(0xFF2563EB),
                        borderColor = Color(0xFF3B82F6),
                        onClick = {
                            if (!hasMedia) {
                                openDocLauncher.launch(
                                    arrayOf("video/*", "application/x-matroska", "application/octet-stream")
                                )
                            } else {
                                controller.togglePlayPause()
                            }
                            lastInteractionTick++
                        }
                    )

                    CompactPillButton(
                        text = "-5s",
                        bgColor = Color(0xFF1E293B),
                        borderColor = Color(0xFF334155),
                        onClick = {
                            controller.seekRelative(-5.0)
                            lastInteractionTick++
                        }
                    )

                    CompactPillButton(
                        text = "+5s",
                        bgColor = Color(0xFF1E293B),
                        borderColor = Color(0xFF334155),
                        onClick = {
                            controller.seekRelative(5.0)
                            lastInteractionTick++
                        }
                    )

                    // Independent FPS Interpolation Dropdown
                    InterpDropdownSelector(
                        selectedId = interpId,
                        maxHz = maxHz,
                        onSelect = { preset ->
                            interpId = preset.id
                            onRequestDisplayMode(preset.kind != "60fps")
                            controller.applyInterpPreset(preset.id)
                            toastMessage = preset.displayLabel(maxHz)
                            lastInteractionTick++
                        }
                    )

                    // Independent Snapdragon SGSR / Anime4K / FSR Upscale Dropdown
                    UpscaleDropdownSelector(
                        selectedId = upscaleId,
                        onSelect = { preset ->
                            upscaleId = preset.id
                            controller.applyUpscalePreset(preset.id)
                            toastMessage = preset.dropdownLabel
                            lastInteractionTick++
                        }
                    )
                }
            }
        }
    }
}

@Composable
private fun StatsRow(label: String, value: String, valueColor: Color = Color(0xFFF8FAFC)) {
    Row {
        Text(
            text = "$label : ",
            color = Color(0xFF94A3B8),
            fontFamily = FontFamily.Monospace,
            fontSize = 11.sp
        )
        Text(
            text = value,
            color = valueColor,
            fontFamily = FontFamily.Monospace,
            fontSize = 11.sp
        )
    }
}

@Composable
private fun CompactPillButton(
    text: String,
    bgColor: Color,
    borderColor: Color,
    onClick: () -> Unit,
) {
    Button(
        onClick = onClick,
        colors = ButtonDefaults.buttonColors(containerColor = bgColor, contentColor = Color.White),
        border = BorderStroke(1.dp, borderColor),
        shape = RoundedCornerShape(6.dp),
        contentPadding = PaddingValues(horizontal = 12.dp, vertical = 6.dp),
        modifier = Modifier.height(34.dp)
    ) {
        Text(text = text, fontSize = 12.sp, fontWeight = FontWeight.SemiBold, maxLines = 1)
    }
}

@Composable
private fun InterpDropdownSelector(
    selectedId: String,
    maxHz: Int,
    onSelect: (InterpPreset) -> Unit,
) {
    var expanded by remember { mutableStateOf(false) }
    val current = MpvPlayerController.INTERP_PRESETS.firstOrNull { it.id == selectedId }
        ?: MpvPlayerController.INTERP_PRESETS[4]

    val bg = when (current.kind) {
        "60fps" -> Color(0xFF059669)
        "vsync" -> Color(0xFF0D9488)
        else -> Color(0xFF1E293B)
    }
    val border = when (current.kind) {
        "60fps" -> Color(0xFF34D399)
        "vsync" -> Color(0xFF2DD4BF)
        else -> Color(0xFF475569)
    }

    Box {
        CompactPillButton(
            text = "${current.displayLabel(maxHz)} ▾",
            bgColor = bg,
            borderColor = border,
            onClick = { expanded = true }
        )
        DropdownMenu(
            expanded = expanded,
            onDismissRequest = { expanded = false },
            modifier = Modifier.background(Color(0xFF111621))
        ) {
            MpvPlayerController.INTERP_PRESETS.forEach { preset ->
                DropdownMenuItem(
                    text = {
                        Text(
                            text = preset.displayLabel(maxHz),
                            color = if (preset.id == selectedId) Color(0xFF38BDF8) else Color(0xFFF1F5F9),
                            fontSize = 13.sp,
                            fontWeight = if (preset.id == selectedId) FontWeight.Bold else FontWeight.Normal
                        )
                    },
                    onClick = {
                        expanded = false
                        onSelect(preset)
                    }
                )
            }
        }
    }
}

@Composable
private fun UpscaleDropdownSelector(
    selectedId: String,
    onSelect: (UpscalePreset) -> Unit,
) {
    var expanded by remember { mutableStateOf(false) }
    val current = MpvPlayerController.UPSCALE_PRESETS.firstOrNull { it.id == selectedId }
        ?: MpvPlayerController.UPSCALE_PRESETS[0]

    val bg = when {
        current.id.startsWith("sgsr") -> Color(0xFFB91C1C)    // Snapdragon Red
        current.id.startsWith("anime4k") -> Color(0xFFA21CAF) // Anime4K Magenta
        current.id == "fsr_1440p" -> Color(0xFF6D28D9)        // FSR Violet
        current.id == "fsr_4k" -> Color(0xFFB45309)           // FSR Amber
        else -> Color(0xFF1E293B)
    }
    val border = when {
        current.id.startsWith("sgsr") -> Color(0xFFF87171)
        current.id.startsWith("anime4k") -> Color(0xFFE879F9)
        current.id == "fsr_1440p" -> Color(0xFFA78BFA)
        current.id == "fsr_4k" -> Color(0xFFFBBF24)
        else -> Color(0xFF475569)
    }

    Box {
        CompactPillButton(
            text = "${current.dropdownLabel} ▾",
            bgColor = bg,
            borderColor = border,
            onClick = { expanded = true }
        )
        DropdownMenu(
            expanded = expanded,
            onDismissRequest = { expanded = false },
            modifier = Modifier.background(Color(0xFF111621))
        ) {
            MpvPlayerController.UPSCALE_PRESETS.forEach { preset ->
                DropdownMenuItem(
                    text = {
                        Text(
                            text = preset.dropdownLabel,
                            color = if (preset.id == selectedId) Color(0xFF38BDF8) else Color(0xFFF1F5F9),
                            fontSize = 13.sp,
                            fontWeight = if (preset.id == selectedId) FontWeight.Bold else FontWeight.Normal
                        )
                    },
                    onClick = {
                        expanded = false
                        onSelect(preset)
                    }
                )
            }
        }
    }
}
