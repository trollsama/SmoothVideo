package org.smoothvideo.android

import android.content.Context
import android.net.Uri
import android.provider.OpenableColumns
import android.view.Surface
import dev.jdtech.mpv.MPVLib
import java.io.File

data class InterpPreset(
    val id: String,
    val kind: String,
    val tscale: String,
    val profileLabel: String,
) {
    fun displayLabel(maxHz: Int): String = when (kind) {
        "60fps" -> "Interp: 60fps • $profileLabel"
        "vsync" -> "Interp: VSync (${maxHz}Hz) • $profileLabel"
        else -> "Interp: OFF"
    }

    fun shortLabel(maxHz: Int): String = when (kind) {
        "60fps" -> "60fps ($profileLabel)"
        "vsync" -> "${maxHz}Hz ($profileLabel)"
        else -> "OFF"
    }
}

data class UpscalePreset(
    val id: String,
    val dropdownLabel: String,
    val shortLabel: String,
)

data class PlaybackTelemetry(
    val positionSec: Double = 0.0,
    val durationSec: Double = 0.0,
    val paused: Boolean = true,
    val sourceFps: Double = 0.0,
    val outputFps: Double = 0.0,
    val displayHz: Double = 60.0,
    val width: Int = 0,
    val height: Int = 0,
    val videoCodec: String = "—",
    val hwdec: String = "mediacodec",
    val vo: String = "gpu",
    val videoSync: String = "display-resample",
    val tscale: String = "oversample",
    val avSyncMs: Double = 0.0,
    val droppedFrames: Int = 0,
)

class MpvPlayerController(context: Context) {

    companion object {
        val INTERP_PRESETS = listOf(
            InterpPreset("off", "off", "oversample", "OFF"),
            InterpPreset("60fps_crisp", "60fps", "oversample", "Crisp"),
            InterpPreset("60fps_balanced", "60fps", "mitchell", "Balanced"),
            InterpPreset("60fps_fluid", "60fps", "linear", "Fluid"),
            InterpPreset("vsync_crisp", "vsync", "oversample", "Crisp"),
            InterpPreset("vsync_balanced", "vsync", "mitchell", "Balanced"),
            InterpPreset("vsync_fluid", "vsync", "linear", "Fluid"),
        )

        val UPSCALE_PRESETS = listOf(
            UpscalePreset("off", "Upscale: OFF", "OFF"),
            UpscalePreset("sgsr_1440p", "Upscale: 1440p (Snapdragon SGSR)", "1440p SGSR"),
            UpscalePreset("sgsr_4k", "Upscale: 4K (Snapdragon SGSR)", "4K SGSR"),
            UpscalePreset("anime4k_1440p", "Upscale: 1440p (Anime4K)", "1440p Anime4K"),
            UpscalePreset("anime4k_4k", "Upscale: 4K (Anime4K)", "4K Anime4K"),
            UpscalePreset("fsr_1440p", "Upscale: 1440p (FSR)", "1440p FSR"),
            UpscalePreset("fsr_4k", "Upscale: 4K (FSR)", "4K FSR"),
        )
    }

    private val appContext = context.applicationContext
    private val shadersDir: File = ShaderAssets.extractAll(appContext)
    private val mpv: MPVLib = MPVLib.create(appContext)
        ?: throw IllegalStateException("Failed to create native libmpv instance")
    private var surfaceAttached = false
    private var destroyed = false

    var currentInterpId: String = "vsync_crisp"
        private set
    var currentUpscaleId: String = "off"
        private set
    var demoSplitEnabled: Boolean = false
        private set

    init {
        mpv.setOptionString("config", "no")
        mpv.setOptionString("vo", "gpu")
        mpv.setOptionString("gpu-context", "android")
        mpv.setOptionString("opengl-es", "yes")
        mpv.setOptionString("ao", "audiotrack,opensles")
        mpv.setOptionString("hwdec", "mediacodec,mediacodec-copy")
        mpv.setOptionString("hwdec-codecs", "h264,hevc,mpeg4,mpeg2video,vp8,vp9,av1")
        mpv.setOptionString("keep-open", "yes")
        mpv.setOptionString("interpolation", "yes")
        mpv.setOptionString("video-sync", "display-resample")
        mpv.setOptionString("tscale", "oversample")
        mpv.setOptionString("scale", "spline36")
        mpv.setOptionString("dscale", "mitchell")
        mpv.setOptionString("demuxer-max-bytes", "104857600")
        mpv.setOptionString("demuxer-max-back-bytes", "33554432")
        mpv.init()
        applyInterpPreset(currentInterpId)
    }

    fun attachSurface(surface: Surface, width: Int, height: Int) {
        if (destroyed) return
        if (width > 0 && height > 0) {
            mpv.setPropertyString("android-surface-size", "${width}x${height}")
        }
        mpv.attachSurface(surface)
        mpv.setPropertyString("vo", "gpu")
        surfaceAttached = true
    }

    fun updateSurfaceSize(width: Int, height: Int) {
        if (destroyed || width <= 0 || height <= 0) return
        mpv.setPropertyString("android-surface-size", "${width}x${height}")
    }

    fun detachSurface() {
        if (destroyed || !surfaceAttached) return
        try {
            mpv.setPropertyString("vo", "null")
        } catch (_: Throwable) {
        }
        mpv.detachSurface()
        surfaceAttached = false
    }

    fun openUri(context: Context, uri: Uri): String {
        if (destroyed) return ""
        val displayName = resolveDisplayName(context, uri)
        if (uri.scheme == "file" && !uri.path.isNullOrEmpty()) {
            mpv.command(arrayOf("loadfile", uri.path!!))
        } else {
            val pfd = context.contentResolver.openFileDescriptor(uri, "r")
                ?: throw IllegalArgumentException("Unable to open video descriptor for $uri")
            val fd = pfd.detachFd()
            mpv.command(arrayOf("loadfile", "fdclose://$fd"))
        }
        mpv.setPropertyBoolean("pause", false)
        return displayName
    }

    private fun resolveDisplayName(context: Context, uri: Uri): String {
        if (uri.scheme == "content") {
            try {
                context.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)
                    ?.use { cursor ->
                        if (cursor.moveToFirst()) {
                            val idx = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                            if (idx >= 0) {
                                val name = cursor.getString(idx)
                                if (!name.isNullOrBlank()) return name
                            }
                        }
                    }
            } catch (_: Throwable) {
            }
        }
        return uri.lastPathSegment?.substringAfterLast('/') ?: "Video"
    }

    fun togglePlayPause() {
        if (destroyed) return
        val eof = mpv.getPropertyBoolean("eof-reached") ?: false
        if (eof) {
            mpv.command(arrayOf("seek", "0", "absolute", "exact"))
            mpv.setPropertyBoolean("pause", false)
            return
        }
        val paused = mpv.getPropertyBoolean("pause") ?: false
        mpv.setPropertyBoolean("pause", !paused)
    }

    fun setPaused(paused: Boolean) {
        if (destroyed) return
        mpv.setPropertyBoolean("pause", paused)
    }

    fun seekAbsolute(seconds: Double) {
        if (destroyed) return
        mpv.command(arrayOf("seek", seconds.coerceAtLeast(0.0).toString(), "absolute", "keyframes"))
    }

    fun seekRelative(deltaSeconds: Double) {
        if (destroyed) return
        mpv.command(arrayOf("seek", deltaSeconds.toString(), "relative", "exact"))
    }

    fun applyInterpPreset(presetId: String) {
        if (destroyed) return
        val preset = INTERP_PRESETS.firstOrNull { it.id == presetId } ?: INTERP_PRESETS[4]
        currentInterpId = preset.id

        when (preset.kind) {
            "60fps" -> {
                mpv.setPropertyDouble("display-fps-override", 60.0)
                mpv.setPropertyString("video-sync", "display-resample")
                mpv.setPropertyString("tscale", preset.tscale)
                mpv.setPropertyString("interpolation", "yes")
            }
            "vsync" -> {
                mpv.setPropertyDouble("display-fps-override", 0.0)
                mpv.setPropertyString("video-sync", "display-resample")
                mpv.setPropertyString("tscale", preset.tscale)
                mpv.setPropertyString("interpolation", "yes")
            }
            else -> {
                mpv.setPropertyString("interpolation", "no")
                mpv.setPropertyString("video-sync", "audio")
                mpv.setPropertyDouble("display-fps-override", 0.0)
            }
        }
    }

    fun applyUpscalePreset(presetId: String) {
        if (destroyed) return
        val preset = UPSCALE_PRESETS.firstOrNull { it.id == presetId } ?: UPSCALE_PRESETS[0]
        currentUpscaleId = preset.id
        syncShadersAndHwdec()
    }

    fun setDemoSplit(enabled: Boolean) {
        if (destroyed) return
        demoSplitEnabled = enabled
        syncShadersAndHwdec()
    }

    private fun syncShadersAndHwdec() {
        val needsCustomShaders = currentUpscaleId != "off" || demoSplitEnabled
        // On Android, opaque mediacodec OES surfaces bypass //!HOOK MAIN user GLSL shaders,
        // whereas mediacodec-copy decodes on Snapdragon hardware video silicon and hands
        // GPU textures to Adreno OpenGL ES / Vulkan so SGSR, Anime4K, FSR & Demo Split run.
        if (needsCustomShaders) {
            mpv.setPropertyString("hwdec", "mediacodec-copy")
            mpv.setPropertyString("scale", "ewa_lanczossharp")
        } else {
            mpv.setPropertyString("hwdec", "mediacodec,mediacodec-copy")
            mpv.setPropertyString("scale", "spline36")
        }

        val chain = ShaderAssets.buildShaderChain(
            context = appContext,
            shadersDir = shadersDir,
            upscaleMode = currentUpscaleId,
            demoEnabled = demoSplitEnabled,
        )
        if (chain.isEmpty()) {
            mpv.command(arrayOf("change-list", "glsl-shaders", "clr", ""))
        } else {
            mpv.setPropertyString("glsl-shaders", chain.joinToString(":"))
        }
    }

    fun pollTelemetry(fallbackHz: Double): PlaybackTelemetry {
        if (destroyed) return PlaybackTelemetry(displayHz = fallbackHz)
        return try {
            val pos = mpv.getPropertyDouble("time-pos") ?: 0.0
            val dur = mpv.getPropertyDouble("duration") ?: 0.0
            val paused = mpv.getPropertyBoolean("pause") ?: true
            val srcFps = mpv.getPropertyDouble("container-fps")
                ?: mpv.getPropertyDouble("estimated-vf-fps")
                ?: 0.0
            val estDisp = mpv.getPropertyDouble("estimated-display-fps") ?: 0.0
            val dispFps = mpv.getPropertyDouble("display-fps") ?: 0.0
            val activeHz = when {
                estDisp > 10.0 -> estDisp
                dispFps > 10.0 -> dispFps
                else -> fallbackHz
            }
            val interpOn = mpv.getPropertyBoolean("interpolation") ?: false
            val preset = INTERP_PRESETS.firstOrNull { it.id == currentInterpId } ?: INTERP_PRESETS[4]
            val outFps = when {
                !interpOn || preset.kind == "off" -> srcFps
                preset.kind == "60fps" -> 60.0
                else -> activeHz
            }
            PlaybackTelemetry(
                positionSec = pos,
                durationSec = dur,
                paused = paused,
                sourceFps = srcFps,
                outputFps = outFps,
                displayHz = activeHz,
                width = mpv.getPropertyInt("width") ?: 0,
                height = mpv.getPropertyInt("height") ?: 0,
                videoCodec = (mpv.getPropertyString("video-format") ?: "—").uppercase(),
                hwdec = mpv.getPropertyString("hwdec-current") ?: "no",
                vo = mpv.getPropertyString("current-vo") ?: "gpu",
                videoSync = mpv.getPropertyString("video-sync") ?: "audio",
                tscale = mpv.getPropertyString("tscale") ?: "oversample",
                avSyncMs = (mpv.getPropertyDouble("avsync") ?: 0.0) * 1000.0,
                droppedFrames = mpv.getPropertyInt("frame-drop-count") ?: 0,
            )
        } catch (_: Throwable) {
            PlaybackTelemetry(displayHz = fallbackHz)
        }
    }

    fun destroy() {
        if (destroyed) return
        destroyed = true
        try {
            if (surfaceAttached) {
                mpv.detachSurface()
                surfaceAttached = false
            }
            mpv.destroy()
        } catch (_: Throwable) {
        }
    }
}
