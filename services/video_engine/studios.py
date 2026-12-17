"""Three-Studio Prompt & Quality Engineering built atop single shared Wan 2.2 TI2V 5B.

Studios:
1. 2D Animation Studio (12 styles)
2. 3D Animation Studio (11 styles — AI 3D-look vs editable Blender 4.5 LTS clearly distinguished)
3. Realistic Video Studio (12 styles)
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class StyleTemplate:
    id: str
    studio: str
    name_tr: str
    prompt_prefix: str
    camera_motion: str
    lighting: str
    negative_prompt: str
    reference_guidance: str
    qc_focus: tuple[str, ...]
    supports_editable_blender: bool = False


_BASE_NEGATIVE = (
    "blurry, distorted anatomy, extra fingers, extra limbs, warped face, flickering textures, "
    "static freeze, watermark, signature, subtitles, text overlay, low resolution, compression artifacts"
)


def _styles_2d() -> list[StyleTemplate]:
    s = "2d_animation"
    return [
        StyleTemplate("anime", s, "Anime", "masterpiece 2D anime animation, crisp cel shading, expressive character acting, fluid keyframe motion", "dynamic dolly pan, subtle parallax background", "dramatic anime rim lighting, volumetric light shafts", f"{_BASE_NEGATIVE}, photorealistic skin, 3d cgi render, plastic surface", "Referans anime lineart ve karakter renk paleti", ("line_consistency", "color_stability", "motion")),
        StyleTemplate("cartoon", s, "Çizgi Film", "vibrant modern 2D cartoon animation, clean bold outlines, lively squash-and-stretch motion", "smooth lateral tracking shot", "bright cheerful studio lighting, soft flat shadows", f"{_BASE_NEGATIVE}, realistic photograph, muddy shadows", "Temiz çizgi film karakter tasarımı", ("color_stability", "character_consistency", "motion")),
        StyleTemplate("manga", s, "Manga", "high-contrast Japanese manga motion illustration, crisp ink hatching, screentone texture, dramatic speed lines", "punch-in close-up camera move", "stark monochrome chiaroscuro with selective accent glow", f"{_BASE_NEGATIVE}, saturated rainbow photo, soft airbrush 3d", "Monokrom veya sınırlı vurgu renkli manga karakter kağıdı", ("contrast", "line_sharpness", "motion")),
        StyleTemplate("hand_drawn", s, "El Çizimi Animasyon", "artisanal hand-drawn frame-by-frame pencil and gouache animation, organic paper texture, subtle boiling lineart", "gentle handheld drift", "warm natural morning window light", f"{_BASE_NEGATIVE}, sterile vector, glossy 3d cgi", "Kâğıt dokulu eskiz ve renk paleti", ("texture_continuity", "motion", "flicker_check")),
        StyleTemplate("watercolor", s, "Suluboya", "painterly watercolor 2D animation, wet-on-wet pigment bleeds, textured cold-press canvas background", "slow lyrical tilt and pan", "soft diffused pastel luminance", f"{_BASE_NEGATIVE}, sharp neon cyberpunk, harsh CGI metal", "Yumuşak suluboya renk skalası", ("color_harmony", "blur_balance", "motion")),
        StyleTemplate("comic", s, "Çizgi Roman", "graphic novel comic-book animation, thick noir ink contours, halftone shading, punchy heroic framing", "dramatic low-angle push-in", "high-contrast dramatic spot lighting", f"{_BASE_NEGATIVE}, blurry photo, flat muted gray", "Çizgi roman mürekkep ve renk paleti", ("line_contrast", "character_consistency", "motion")),
        StyleTemplate("retro_animation", s, "Retro Animasyon", "classic 1980s vintage cel animation look, subtle film grain, hand-painted matte backdrop", "classic multiplane camera pan", "warm tungsten nostalgia lighting", f"{_BASE_NEGATIVE}, ultra modern glossy CGI, digital neon", "Vintage selüloit renk tonları", ("grain_stability", "color_consistency", "motion")),
        StyleTemplate("pixel_art", s, "Pixel Art", "16-bit and 32-bit crisp pixel-art animation, clean sprite silhouette, dithering sky gradients, retro arcade charm", "side-scrolling parallax camera", "crisp emissive pixel highlights", f"{_BASE_NEGATIVE}, smooth vector curve, realistic skin pores, blurry smudge", "Sabit piksel ızgarası ve sınırlı renk paleti", ("pixel_crispness", "motion")),
        StyleTemplate("vector_animation", s, "Vektörel Animasyon", "sleek geometric vector flat motion animation, razor-sharp bezier curves, clean minimal gradients", "smooth ease-in-out slide pan", "even clean studio key light", f"{_BASE_NEGATIVE}, noisy film grain, muddy textures, deformed faces", "Kurumsal/minimalist vektör renk şeması", ("edge_cleanliness", "color_consistency", "motion")),
        StyleTemplate("educational_video", s, "Eğitim Videoları", "clear visual explainer 2D animation, structured clean composition, readable visual metaphors, engaging motion", "calm steady framing zoom", "bright evenly balanced daylight illumination", f"{_BASE_NEGATIVE}, chaotic visual clutter, dark horror shadows", "Net eğitsel ikonografi ve temiz arka plan", ("clarity", "motion", "anti_clutter")),
        StyleTemplate("kids_story", s, "Çocuk Hikâyeleri", "warm storybook 2D illustration in motion, adorable friendly proportions, soft painterly pastel textures", "gentle storybook pan", "golden cozy fairytale sunlight", f"{_BASE_NEGATIVE}, scary horror elements, dark gritty gore, sharp harsh shadows", "Sıcak masalsı karakter referansı", ("friendliness", "color_warmth", "character_consistency")),
        StyleTemplate("motion_graphics", s, "Motion Graphics", "kinetic typographic-ready editorial motion graphics, abstract geometric choreography, fluid depth layers", "snappy orbital camera slide", "crisp rim glow and clean matte gradients", f"{_BASE_NEGATIVE}, messy hand sketch, deformed human hands", "Geometrik sahne referansı", ("motion_smoothness", "temporal_stability")),
    ]


def _styles_3d() -> list[StyleTemplate]:
    s = "3d_animation"
    return [
        StyleTemplate("cinematic_cgi", s, "Sinematik CGI", "feature-film quality 3D CGI animation, physically based subsurface materials, micro-detailed clothing and environment", "sweeping cinematic crane shot", "global illumination, soft cinematic key and rim light", f"{_BASE_NEGATIVE}, flat 2d lineart, cheap plastic low-res", "3D karakter görünüm referansı (Wan 2.2 AI 3D görünümlü video)", ("lighting_consistency", "character_consistency", "motion"), supports_editable_blender=True),
        StyleTemplate("stylized_3d", s, "Stilize 3D Çizgi Film", "appealing stylized 3D animated movie look, expressive oversized eyes, soft tactile cloth and hair groom", "smooth character-following tracking cam", "warm sculpted three-point studio lighting", f"{_BASE_NEGATIVE}, uncanny realistic skin, flat 2d paper", "Stilize 3D karakter referans karesi", ("character_consistency", "expression", "motion"), supports_editable_blender=True),
        StyleTemplate("realistic_3d", s, "Gerçekçi 3D Animasyon", "photorealistic Unreal/Octane-style 3D animation, accurate reflections, realistic cloth physics", "smooth Steadicam push-in", "raytraced HDR daylight with soft bounce fill", f"{_BASE_NEGATIVE}, flat cartoon ink lines, clay lumps", "Gerçekçi 3D sahne ışık/materyal referansı", ("material_realism", "temporal_stability", "motion"), supports_editable_blender=True),
        StyleTemplate("stop_motion", s, "Stop Motion", "tactile handcrafted miniature stop-motion animation, visible felt and wood grain textures, authentic miniature depth of field", "miniature macro rail pan", "warm tabletop practical key lamp", f"{_BASE_NEGATIVE}, glossy smooth plastic CGI, flat vector", "Minyatür set dokusu referansı", ("texture_detail", "character_consistency", "motion")),
        StyleTemplate("game_cinematic", s, "Oyun Sinematiği", "AAA dark-fantasy/action game pre-rendered cinematic, detailed armor plates, atmospheric embers and dust", "dramatic low-angle orbit camera", "moody volumetric fog, rim highlights", f"{_BASE_NEGATIVE}, flat 2d drawing, static HUD UI bars", "Zırh/silah/karakter konsept referansı", ("armor_consistency", "motion", "lighting")),
        StyleTemplate("fantasy_animation", s, "Fantastik Animasyon", "enchanted 3D fantasy animation, floating crystalline particles, mythic architecture, rich magical atmosphere", "soaring aerial glide toward subject", "ethereal bioluminescent + golden twilight", f"{_BASE_NEGATIVE}, plain office background, muddy noise", "Fantastik karakter ve mekan referansı", ("atmosphere", "character_consistency", "motion")),
        StyleTemplate("sci_fi_3d", s, "Bilim Kurgu", "sleek futuristic sci-fi 3D animation, brushed titanium, holographic panels, clean atmospheric depth", "slow futuristic dolly zoom", "cool cyan and amber practical cockpit lighting", f"{_BASE_NEGATIVE}, medieval rustic clay, blurry smear", "Sci-fi kıyafet ve kokpit referansı", ("geometry_stability", "motion"), supports_editable_blender=True),
        StyleTemplate("product_commercial_3d", s, "3D Ürün Reklamı", "ultra-clean luxury 3D product hero commercial, crisp specular reflections, macro studio turntable motion", "silky macro orbit and rack focus", "precision softbox studio gradient highlights", f"{_BASE_NEGATIVE}, warped product text, dirty scratches, chaotic hand", "Ürün geometrisi referansı (gerçek düzenlenebilir sahne için Blender önerilir)", ("product_shape", "specular_stability", "motion"), supports_editable_blender=True),
        StyleTemplate("low_poly", s, "Low-Poly", "clean faceted low-poly 3D art animation, crisp flat-shaded triangles, cohesive geometric silhouette", "steady isometric pan", "crisp stylized sun directional shadow", f"{_BASE_NEGATIVE}, high-frequency photo pores, blurry smudge", "Low-poly renk ve poligon stili", ("facet_stability", "motion")),
        StyleTemplate("claymation", s, "Claymation", "handmade claymation 3D animation, subtle thumbprint clay texture, charming tactile miniature proportions", "macro tabletop dolly move", "soft warm miniature stage spotlight", f"{_BASE_NEGATIVE}, shiny chrome CGI, sharp 2d pen lines", "Kil dokulu karakter referansı", ("clay_texture", "character_consistency", "motion")),
        StyleTemplate("voxel_animation", s, "Voxel Animasyon", "crisp modular voxel 3D animation, glowing cube blocks, crisp ambient occlusion between voxels", "smooth isometric flythrough", "clean voxel sunbeams and soft ambient bounce", f"{_BASE_NEGATIVE}, smooth organic curves, realistic photograph", "Voxel küp yapı referansı", ("block_consistency", "motion")),
    ]


def _styles_realistic() -> list[StyleTemplate]:
    s = "realistic_video"
    return [
        StyleTemplate("photorealistic", s, "Fotogerçekçi Video", "photorealistic 35mm cinema live-action footage, authentic natural skin texture, realistic fabric folds, natural motion cadence", "natural subtle Steadicam push-in", "natural golden hour directional light, authentic lens bokeh", f"{_BASE_NEGATIVE}, anime cel shading, plastic CGI skin, cartoon outline", "Gerçekçi karakter yüz & kıyafet referansı", ("photorealism", "character_consistency", "anatomy_check", "motion")),
        StyleTemplate("cinematic_short", s, "Sinematik Kısa Film", "anamorphic indie cinema film still in motion, shallow depth of field, rich filmic color grade, natural acting", "measured slow dolly track", "dramatic motivated key light and soft practical shadows", f"{_BASE_NEGATIVE}, cartoon, oversaturated neon, shaky smear", "Sinematik oyuncu & sahne ışık referansı", ("filmic_grade", "character_consistency", "motion")),
        StyleTemplate("horror_story", s, "Korku Hikâyesi", "tense atmospheric psychological horror live-action scene, eerie mist, shadowy corridors, subtle ominous motion", "creeping slow push-in handheld", "chilly moonlight and flickering low tungsten practical", f"{_BASE_NEGATIVE}, bright cheerful cartoon, goofy comedic expression", "Karanlık atmosfer ve karakter referansı", ("atmosphere", "motion", "darkness_detail")),
        StyleTemplate("documentary", s, "Belgesel", "authentic broadcast documentary cinematography, crisp observational realism, natural unposed environment", "steady observational pan", "authentic natural overcast or daylight", f"{_BASE_NEGATIVE}, fantasy sci-fi glow, cartoon lines", "Gerçekçi mekan & konu referansı", ("realism", "stability", "motion")),
        StyleTemplate("nature", s, "Doğa", "BBC-grade ultra-clear nature cinematography, crisp foliage/water micro-motion, majestic scale, vibrant natural colors", "sweeping gentle landscape drift", "crisp morning golden sunlight", f"{_BASE_NEGATIVE}, plastic CGI rocks, artificial neon trees", "Doğal manzara ve mevsim referansı", ("detail_clarity", "motion")),
        StyleTemplate("animals", s, "Hayvanlar", "wildlife telephoto documentary footage, realistic fur and feather motion, authentic animal posture and eye glint", "smooth telephoto tracking follow", "warm natural savanna/forest daylight", f"{_BASE_NEGATIVE}, extra legs, mutated animal head, cartoon mascot", "Hayvan türü ve doğal ortam referansı", ("anatomy_check", "fur_detail", "motion")),
        StyleTemplate("sci_fi_live", s, "Bilim Kurgu", "grounded live-action sci-fi cinema footage, realistic physical textures, cinematic anamorphic lens, atmospheric depth", "controlled slow orbital track", "cool moody practical light with volumetric haze", f"{_BASE_NEGATIVE}, cheap flat cartoon, deformed horizon", "Gerçekçi mekan, doğa veya kıyafet konsepti", ("scene_adherence", "motion")),
        StyleTemplate("historical_story", s, "Tarihî Hikâyeler", "historically grounded period-drama live-action scene, authentic period fabrics, candlelit stone and wood textures", "regal slow tracking shot", "warm flickering torchlight and diffused window beams", f"{_BASE_NEGATIVE}, modern smartphones, neon LEDs, cartoon", "Dönem kostümü & mekan referansı", ("period_accuracy", "character_consistency", "motion")),
        StyleTemplate("product_ad", s, "Ürün Reklamı", "studio commercial live-action product showcase, crisp surface textures, dynamic natural water/light interplay", "precision slider macro reveal", "clean studio softbox and crisp rim light", f"{_BASE_NEGATIVE}, warped brand shape, dirty blurry artifacts", "Ürün referans görseli", ("shape_stability", "lighting", "motion")),
        StyleTemplate("social_media", s, "Sosyal Medya İçeriği", "punchy modern creator vertical live-action shot, vibrant clean look, immediate visual hook in frame 1", "energetic fast push-in", "bright crisp modern ring/window key light", f"{_BASE_NEGATIVE}, dull muddy darkness, blurry subject", "Modern içerik üretici sahne referansı", ("first_frame_hook", "clarity", "motion")),
        StyleTemplate("music_video", s, "Müzik Klibi", "stylized cinematic music video footage, expressive silhouette, dynamic light sweep, rhythmic visual energy", "rhythmic sweeping crane/gimbal move", "atmospheric backlight haze and rich color contrast", f"{_BASE_NEGATIVE}, dull flat office lighting, frozen frame", "Sahne ve sanatçı stil referansı", ("rhythm_motion", "color_grade")),
        StyleTemplate("motivation", s, "Motivasyon Videoları", "inspiring cinematic dawn/urban achievement live-action footage, determined posture, crisp athletic/focused movement", "heroic low-angle push-in", "warm rising sun rim light", f"{_BASE_NEGATIVE}, comical cartoon, deformed limbs", "Karakter ve ilham verici mekan referansı", ("mood", "character_consistency", "motion")),
    ]


STUDIO_DEFINITIONS: dict[str, dict[str, Any]] = {
    "2d_animation": {
        "id": "2d_animation",
        "name_tr": "2D Animation Studio",
        "subtitle_tr": "Anime, Çizgi Film, Manga, Suluboya, Pixel Art ve Eğitim — Tek Wan 2.2 Motoru",
        "shared_video_engine": "Wan 2.2 TI2V 5B (Apache-2.0)",
        "editable_3d_note_tr": "",
        "styles": _styles_2d(),
    },
    "3d_animation": {
        "id": "3d_animation",
        "name_tr": "3D Animation Studio",
        "subtitle_tr": "Sinematik CGI, Stilize 3D, Claymation, Low-Poly — AI 3D Görünüm + Blender 4.5 LTS Seçeneği",
        "shared_video_engine": "Wan 2.2 TI2V 5B (AI 3D-Look) / Blender 4.5 LTS (Düzenlenebilir 3D)",
        "editable_3d_note_tr": "Not: Wan 2.2 ile üretilen 3D görünümlü videolar piksel tabanlıdır; gerçekten düzenlenebilir .blend sahneleri için Blender 4.5 LTS modu seçilebilir.",
        "styles": _styles_3d(),
    },
    "realistic_video": {
        "id": "realistic_video",
        "name_tr": "Realistic Video Studio",
        "subtitle_tr": "Fotogerçekçi, Sinematik Kısa Film, Belgesel, Doğa, Tarih ve Reklam — Tek Wan 2.2 Motoru",
        "shared_video_engine": "Wan 2.2 TI2V 5B (Apache-2.0)",
        "editable_3d_note_tr": "",
        "styles": _styles_realistic(),
    },
}


def get_studio_catalog() -> dict[str, Any]:
    return {
        sid: {
            "id": data["id"],
            "name_tr": data["name_tr"],
            "subtitle_tr": data["subtitle_tr"],
            "shared_video_engine": data["shared_video_engine"],
            "editable_3d_note_tr": data["editable_3d_note_tr"],
            "styles": [asdict(st) for st in data["styles"]],
        }
        for sid, data in STUDIO_DEFINITIONS.items()
    }


def resolve_style_template(studio_id: str, style_id: str) -> StyleTemplate:
    studio = STUDIO_DEFINITIONS.get(studio_id) or STUDIO_DEFINITIONS["realistic_video"]
    for st in studio["styles"]:
        if st.id == style_id:
            return st
    return studio["styles"][0]


EMOTION_EN_MAP: dict[str, str] = {
    "dogal_anlatici": "calm clear documentary focus",
    "merak": "curious intrigued atmosphere",
    "gizem": "mysterious suspenseful tension",
    "sicaklik": "warm heartfelt mood",
    "sicak_samimi": "warm friendly atmosphere",
    "gerilim": "tense dramatic suspense",
    "korku_fisilti": "eerie spine-chilling dread",
    "heyecan": "energetic exciting momentum",
    "heyecanli": "energetic dynamic excitement",
    "hayranlik": "awe-inspiring wonder",
    "saskinlik": "dramatic revelation surprise",
    "uzgunluk": "melancholic solemn tone",
    "mizah": "playful comedic energy",
    "sakin_aciklama": "clear composed visual storytelling",
    "kararli": "determined resolute intensity",
    "enerjik_belgesel": "dynamic cinematic documentary energy",
    "kizgin": "intense angry dramatic confrontational energy",
    "nese": "joyful bright cheerful energy",
}


def _translate_emotion_en(emotion: str) -> str:
    low = (emotion or "").strip().lower()
    if not low:
        return ""
    if low in EMOTION_EN_MAP:
        return EMOTION_EN_MAP[low]
    # Preserve ASCII/English descriptions cleanly, strip raw Turkish diacritics fallback
    if low.isascii() and "_" not in low:
        return low
    return "cinematic expressive mood"


def build_studio_prompt(
    *,
    studio_id: str,
    style_id: str,
    scene_description: str,
    character_prompt_token: str = "",
    camera_override: str = "",
    emotion: str = "",
) -> dict[str, Any]:
    """Build clean positive/negative Wan 2.2 prompt with scene subject FIRST, optional character, and English emotion."""
    st = resolve_style_template(studio_id, style_id)
    parts = [st.prompt_prefix]
    if scene_description.strip():
        parts.append(scene_description.strip())
    if character_prompt_token.strip():
        parts.append(character_prompt_token.strip())
    emo_en = _translate_emotion_en(emotion)
    if emo_en:
        parts.append(f"mood: {emo_en}")
    cam = camera_override.strip() or st.camera_motion
    parts.append(f"camera: {cam}")
    parts.append(f"lighting: {st.lighting}")
    parts.append("smooth temporal coherence, sharp focus, rich natural motion")
    positive = ", ".join(p for p in parts if p)
    return {
        "studio_id": st.studio,
        "style_id": st.id,
        "style_name_tr": st.name_tr,
        "positive_prompt": positive,
        "negative_prompt": st.negative_prompt,
        "camera_motion": cam,
        "lighting": st.lighting,
        "qc_focus": list(st.qc_focus),
        "supports_editable_blender": st.supports_editable_blender,
    }
