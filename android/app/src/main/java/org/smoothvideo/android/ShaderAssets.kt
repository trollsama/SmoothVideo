package org.smoothvideo.android

import android.content.Context
import java.io.File

object ShaderAssets {

    private val SHADER_FILES = listOf(
        "sgsr_1440p.glsl",
        "sgsr_4k.glsl",
        "upscale_1440p.glsl",
        "upscale_4k.glsl",
        "anime4k_1440p.glsl",
        "anime4k_4k.glsl",
        "demo_save_orig.glsl",
        "demo_split.glsl",
        "demo_split_rtx.glsl",
    )

    fun extractAll(context: Context): File {
        val outDir = File(context.filesDir, "shaders")
        if (!outDir.exists()) {
            outDir.mkdirs()
        }
        for (name in SHADER_FILES) {
            val target = File(outDir, name)
            context.assets.open("shaders/$name").use { input ->
                target.outputStream().use { output ->
                    input.copyTo(output)
                }
            }
        }
        return outDir
    }

    private fun shaderFileForMode(shadersDir: File, upscaleMode: String): File? {
        val filename = when (upscaleMode) {
            "sgsr_1440p" -> "sgsr_1440p.glsl"
            "sgsr_4k" -> "sgsr_4k.glsl"
            "anime4k_1440p" -> "anime4k_1440p.glsl"
            "anime4k_4k" -> "anime4k_4k.glsl"
            "fsr_1440p" -> "upscale_1440p.glsl"
            "fsr_4k" -> "upscale_4k.glsl"
            else -> null
        } ?: return null
        val file = File(shadersDir, filename)
        return if (file.isFile) file else null
    }

    fun buildShaderChain(
        context: Context,
        shadersDir: File,
        upscaleMode: String,
        demoEnabled: Boolean,
    ): List<String> {
        val upFile = shaderFileForMode(shadersDir, upscaleMode)
        if (!demoEnabled) {
            return if (upFile != null) listOf(upFile.absolutePath) else emptyList()
        }

        if (upFile != null) {
            val saveOrig = File(shadersDir, "demo_save_orig.glsl").readText()
            val upSrc = upFile.readText()
            val splitSrc = File(shadersDir, "demo_split.glsl").readText()
            val composite = File(context.cacheDir, "sv_demo_${upscaleMode}.glsl")
            composite.writeText("$saveOrig\n\n$upSrc\n\n$splitSrc")
            return listOf(composite.absolutePath)
        }

        val fallbackSplit = File(shadersDir, "demo_split_rtx.glsl")
        return if (fallbackSplit.isFile) listOf(fallbackSplit.absolutePath) else emptyList()
    }
}
