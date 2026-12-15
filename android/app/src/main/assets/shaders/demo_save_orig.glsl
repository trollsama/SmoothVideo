// Snapshots pre-shader MAIN frame for SVP-style vertical Before/After split comparison.

//!HOOK MAIN
//!BIND HOOKED
//!SAVE SV_ORIG
//!DESC SmoothVideo Demo Save Original

vec4 hook() {
    return HOOKED_tex(HOOKED_pos);
}
