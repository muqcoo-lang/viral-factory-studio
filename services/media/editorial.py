"""Local editorial drafts & topic-grounded hook generation (never enqueues production jobs automatically)."""
from __future__ import annotations

import json
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

VISUAL_STYLE_MAP: dict[str, str] = {
    "illustrated": "2d_motion",
    "blender": "3d_blender",
    "documentary": "ai_2_5d",
    "2d_motion": "2d_motion",
    "3d_blender": "3d_blender",
    "ai_2_5d": "ai_2_5d",
    "hybrid": "hybrid",
}

VisualStyle = Literal[
    "2d_motion",
    "3d_blender",
    "ai_2_5d",
    "hybrid",
    "illustrated",
    "blender",
    "documentary",
]

Template3D = Literal[
    "auto_topic",
    "mechanical_loop",
    "planet_scale",
    "marble_physics",
    "exploded_assembly",
    "robot_story",
    "miniature_diorama",
]

VALID_2D_TEMPLATES: tuple[str, ...] = (
    "news_brief",
    "map_zoom",
    "doc_highlight",
    "comparison_ab",
    "myth_vs_fact",
    "countdown_top5",
    "biography_card",
)

_BANNED_HOOK_CLICHES_RE = re.compile(
    r"(?:herkes bunu konuşuyor|inanamayacaksınız|büyük resmi görelim|"
    r"şok olacaksınız|kimsenin fark etmediği|sonuna kadar izle)",
    re.IGNORECASE,
)


class Shot(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="ignore")
    narration: str = Field(min_length=4, max_length=450)
    image_prompt: str = Field(min_length=4, max_length=1000)
    render_engine: Literal["auto", "2d_motion", "ai_2_5d", "3d_blender"] = "auto"
    template_2d: str = Field(default="news_brief", max_length=48)
    on_screen_label: str = Field(default="", max_length=60)
    emotion: str = Field(default="merak", max_length=32)
    visual_data: dict[str, Any] = Field(default_factory=dict)


class Brief(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="ignore")
    topic: str = Field(min_length=3, max_length=180)
    context: str = Field(default="", max_length=2500)
    angle: str = Field(default="", max_length=450)
    visual_style: VisualStyle
    template: Template3D = "auto_topic"
    scene_count: int = Field(default=5, ge=4, le=6)
    aspect_ratio: Literal["9:16", "16:9"] = "9:16"


class Approved(Brief):
    delivery: Literal[
        "reference",
        "sakin_aciklama",
        "merak",
        "gizem",
        "sicak_samimi",
        "gerilim",
        "heyecan",
        "uzgunluk",
        "mizah",
    ] = "reference"
    hook: str = Field(min_length=4, max_length=300)
    scenes: list[Shot] = Field(min_length=4, max_length=6)
    use_moneyprinter: bool = False
    confirmed: Literal[True]


def _extract_json_dict(raw_text: str) -> dict[str, Any] | None:
    txt = (raw_text or "").strip()
    if not txt:
        return None
    try:
        parsed = json.loads(txt)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass
    m = re.search(r"\{[\s\S]*\}", txt)
    if not m:
        return None
    frag = m.group(0)
    for suffix in ("", "]}", '"}]}', '"]}'):
        try:
            cand = json.loads(frag + suffix)
            if isinstance(cand, dict):
                return cand
        except Exception:
            continue
    return None


def _call_editorial_llm(
    role: str,
    system_prompt: str,
    user_prompt: str,
    *,
    max_tokens: int = 2400,
    temperature: float = 0.55,
) -> tuple[dict[str, Any], str]:
    """Call local Lemonade LLM via Role Router (`Gemma-4-12B-it-GGUF` or configured role model)."""
    from services.factory.role_router import call_role_llm
    from services.model_router.lemonade_client import ensure_lemonade_server_running

    ensure_lemonade_server_running()

    last_err = ""
    temps = (temperature, max(0.15, round(temperature - 0.25, 2)))
    for attempt_temp in temps:
        resp = call_role_llm(
            role,
            system_prompt,
            user_prompt,
            max_tokens=max_tokens,
            temperature=attempt_temp,
            json_mode=True,
            timeout_sec=180.0,
        )
        if not resp.get("ok"):
            last_err = str(resp.get("error") or "Yerel AI modeli yanıt vermedi")
            continue
        cand = resp.get("parsed_json")
        if not isinstance(cand, dict):
            cand = _extract_json_dict(str(resp.get("content") or ""))
        if isinstance(cand, dict):
            return cand, str(resp.get("model_used") or "Gemma-4-12B-it-GGUF")
        last_err = "Yerel model geçerli JSON üretemedi"

    raise RuntimeError(
        f"Yerel AI planlama başarısız ({last_err or 'Lemonade sunucusuna erişilemedi'}). "
        "Lütfen Lemonade sunucusunu kontrol edip tekrar deneyin."
    )


def _needs_enrichment(context: str) -> bool:
    c = (context or "").strip()
    if len(c) < 80:
        return True
    low = c.lower()
    return "wikipedia görüntülenme:" in low or "günlük arama trendi" in low


def _enrich_topic_context(topic: str, context: str, *, lang: str = "tr") -> str:
    clean_ctx = (context or "").strip()
    if not _needs_enrichment(clean_ctx):
        return clean_ctx[:2400]
    try:
        from services.trends.adapters import fetch_wikipedia_topic_summary

        wiki = fetch_wikipedia_topic_summary(topic, lang=lang, timeout_sec=6.0)
        ext = str(wiki.get("extract") or "").strip()
        if len(ext) >= 40:
            if clean_ctx and "günlük arama trendi" not in clean_ctx.lower() and "wikipedia görüntülenme:" not in clean_ctx.lower():
                return f"{clean_ctx}\n\nEk bağlam: {ext}"[:2400]
            return ext[:2400]
    except Exception:
        pass
    return clean_ctx[:2400]


def prepare(brief: Brief) -> dict[str, Any]:
    """Generate 5 sharp Turkish hooks + a deep, visually tailored multi-scene draft for user confirmation."""
    eff_style = VISUAL_STYLE_MAP.get(brief.visual_style, "ai_2_5d")
    eff_context = _enrich_topic_context(brief.topic, brief.context, lang="tr")
    aspect_hint = "vertical 9:16" if brief.aspect_ratio == "9:16" else "widescreen 16:9"
    target_scenes = int(brief.scene_count or 5)

    style_guidance = {
        "2d_motion": (
            f"GÖRSEL MOD = `2d_motion` (Tüm sahneler için `render_engine='2d_motion'`). "
            "Her sahne için uygun `template_2d` seç (`news_brief`, `map_zoom`, `doc_highlight`, `comparison_ab`, `myth_vs_fact`, `countdown_top5`, `biography_card`), "
            "kısa 2-4 kelimelik Türkçe `on_screen_label` ve gerçek olgulara dayalı `visual_data` doldur "
            "(örn. `comparison_ab` için `left_label`/`right_label`/`left_value`/`right_value`, `myth_vs_fact` için `myth`/`fact`, "
            "`map_zoom` için `origin`/`destination`/`distance_label`, `doc_highlight` için `quote_lines`)."
        ),
        "3d_blender": (
            f"GÖRSEL MOD = `3d_blender` (Tüm sahneler için `render_engine='3d_blender'`). "
            + (
                f"Seçili 3B sahne şablonu: `{brief.template}`."
                if brief.template != "auto_topic"
                else "Konuya uygun 3B mekân ve kamera derinliğini betimleyen sinematik İngilizce `image_prompt` yaz."
            )
        ),
        "ai_2_5d": (
            f"GÖRSEL MOD = `ai_2_5d` (Tüm sahneler için `render_engine='ai_2_5d'`). "
            f"Her sahne için farklı kamera açılı (extreme close-up, wide shot, over-the-shoulder, low-angle) 18-28 kelimelik İngilizce `image_prompt` yaz; "
            f"ASLA tablet/telefon ekranı/yazı/tabela yakın çekimi tarif etme ve sonuna `{aspect_hint}, photorealistic 35mm film still, no text, no words, no watermarks` ekle."
        ),
        "hybrid": (
            f"GÖRSEL MOD = `hybrid` (Sahneleri akıllıca dağıt: açılış ve duygusal anlarda `ai_2_5d`, veri/harita/karşılaştırma anlatırken `2d_motion`, "
            "mekanik/ölçek vurgusunda `3d_blender`). `2d_motion` sahnelerinde `template_2d` ve `visual_data` doldur; "
            f"`ai_2_5d` sahnelerinde ekransız/yazısız `{aspect_hint}` fotogerçekçi İngilizce `image_prompt` yaz."
        ),
    }[eff_style]

    sys_prompt = (
        "Sen ödüllü bir Türkçe kısa belgesel ve haber-analiz yönetmenisin.\n"
        "Görevin: Yüzeysel özetler veya tıklama tuzağı klişeler yerine, verilen konu ve kaynak bağlamına "
        "tam oturan 5 vurucu Türkçe açılış kancası ve somut olgularla örülü derin sahne planı hazırlamak.\n\n"
        "KESİN KURALLAR:\n"
        "1. ASLA 'herkes bunu konuşuyor', 'inanamayacaksınız', 'büyük resmi görelim', 'ilk başta sıradan duruyordu' gibi klişe/dolgu yazma.\n"
        "2. Verilen bağlamda isim, tarih, kurum, mekanizma veya olgu varsa MUTLAKA kullan; kaynakta geçmeyen hayali sayı, alıntı veya olay uydurma.\n"
        "3. `hooks`: TAM 5 FARKLI Türkçe açılış cümlesi üret:\n"
        "   - 1. Çarpıcı/merak uyandıran somut soru\n"
        "   - 2. Kaynaktaki en şaşırtıcı somut ayrıntı\n"
        "   - 3. Yaygın bir yanılgıyı kıran karşıt tespit\n"
        "   - 4. Perde arkasındaki neden-sonuç veya mekanizma\n"
        "   - 5. İzleyiciyi taraf seçmeye çağıran keskin ikilem\n"
        f"4. `scenes`: TAM {target_scenes} sahne yaz. Her sahnenin `narration` alanı 12-24 kelimelik akıcı Türkçe olsun. "
        "Sahne 1 açılış kancasını tekrar etmeden olayı/çatışmayı kurar; orta sahneler nasıl/neden sorusunu somut kanıtlarla açar; son sahne net bir sonuç ve izleyici sorusuyla biter.\n"
        f"5. {style_guidance}\n"
        "Sadece geçerli JSON döndür:\n"
        '{"hooks":["...", "...", "...", "...", "..."],'
        '"scenes":[{"narration":"...", "image_prompt":"...", "render_engine":"2d_motion|ai_2_5d|3d_blender", '
        '"template_2d":"news_brief|map_zoom|doc_highlight|comparison_ab|myth_vs_fact|countdown_top5|biography_card", '
        '"on_screen_label":"2-4 KELİME", "emotion":"merak|gizem|saskinlik|gerilim|heyecan|sicak_samimi", "visual_data":{}}]}'
    )

    user_payload = {
        "konu": brief.topic,
        "kaynak_baglami": eff_context or "(Ek kaynak özeti verilmedi — yalnızca doğrulanabilir genel bilgiye ve konunun çekirdek mantığına dayan.)",
        "hedef_soru_veya_aci": brief.angle or "Konunun en ilginç mekanizmasını ve insana dokunan boyutunu anlat.",
        "gorsel_mod": eff_style,
        "ucboyut_sablon": brief.template,
        "sahne_sayisi": target_scenes,
        "en_boy_orani": brief.aspect_ratio,
    }

    data, model_used = _call_editorial_llm(
        "creative_script",
        sys_prompt,
        json.dumps(user_payload, ensure_ascii=False),
        max_tokens=2400,
        temperature=0.55,
    )

    raw_hooks = [
        str(x).strip()
        for x in (data.get("hooks") or [])
        if isinstance(x, str) and 8 <= len(x.strip()) <= 280 and not _BANNED_HOOK_CLICHES_RE.search(x)
    ]
    hooks = list(dict.fromkeys(raw_hooks))

    raw_scenes = list(data.get("scenes") or [])[:target_scenes]
    shots: list[dict[str, Any]] = []
    for idx, raw_sc in enumerate(raw_scenes, start=1):
        if not isinstance(raw_sc, dict):
            continue
        if eff_style in ("2d_motion", "3d_blender", "ai_2_5d"):
            sc_engine = eff_style
        else:
            cand_eng = str(raw_sc.get("render_engine") or "auto").strip()
            sc_engine = cand_eng if cand_eng in ("2d_motion", "ai_2_5d", "3d_blender") else (
                "ai_2_5d" if idx in (1, len(raw_scenes)) else "2d_motion"
            )
        tmpl_2d = str(raw_sc.get("template_2d") or "news_brief").strip()
        if tmpl_2d not in VALID_2D_TEMPLATES:
            tmpl_2d = "news_brief"
        narr = str(raw_sc.get("narration") or "").strip()
        iprompt = str(raw_sc.get("image_prompt") or f"Cinematic scene representing {brief.topic}, {aspect_hint}, no text, no watermarks").strip()
        if len(narr) < 4:
            continue
        shot_obj = Shot.model_validate(
            {
                "narration": narr,
                "image_prompt": iprompt,
                "render_engine": sc_engine,
                "template_2d": tmpl_2d,
                "on_screen_label": str(raw_sc.get("on_screen_label") or f"SAHNE {idx}").strip()[:60],
                "emotion": str(raw_sc.get("emotion") or "merak").strip()[:32],
                "visual_data": raw_sc.get("visual_data") if isinstance(raw_sc.get("visual_data"), dict) else {},
            }
        )
        shots.append(shot_obj.model_dump())

    if len(hooks) < 2 or len(shots) < 4:
        raise ValueError(
            "Yerel model yeterli sayıda özgün kanca ve sahne üretemedi. Lütfen konuyu biraz daha netleştirip tekrar deneyin."
        )

    return {
        "hooks": hooks[:5],
        "scenes": shots,
        "enriched_context": eff_context[:900],
        "visual_style": eff_style,
        "model_used": model_used,
    }


def trend_hooks(
    title: str,
    summary: str,
    category: str,
    *,
    region: str = "TR",
    salt: int = 0,
) -> tuple[list[dict[str, Any]], str | None, str | None, str]:
    """Generate 5 genuinely topic-grounded Turkish hooks for a Trend Radar candidate via local LLM."""
    from services.trends.engine import PRIMARY_CATEGORIES, _extract_grounding_clause

    clean_title = str(title or "").strip()[:160]
    eff_summary = _enrich_topic_context(clean_title, str(summary or "").strip(), lang="tr" if region.upper() == "TR" else "en")
    variety_hint = f" (Tur #{salt + 1}: tamamen yeni açılar)" if salt > 0 else ""

    sys_prompt = (
        "Sen Türkiye'nin en iyi kısa belgesel ve viral haber kancası yazarısın.\n"
        "Verilen haber başlığı ve kaynak özetindeki gerçek olguları kullanarak 5 FARKLI, çarpıcı ve DOĞAL TÜRKÇE açılış kancası üret.\n"
        "KESİN KURALLAR:\n"
        "- İngilizce başlığı doğrudan yapıştırma; gerekirse haberi doğal Türkçe başlığa (`title_tr`) çevir.\n"
        "- 'Herkesin gözden kaçırdığı', 'inanamayacaksınız', 'büyük resmi görelim' gibi klişeler YASAK.\n"
        "- Haber spor değilse ASLA spor/maç metaforu kurma; olgusal çerçeveye sadık kal.\n"
        "- Kaynakta olmayan sahte istatistik veya alıntı ekleme.\n"
        "Sadece geçerli JSON döndür."
    )
    user_prompt = (
        f"Başlık: {clean_title}\n"
        f"Özet: {eff_summary or '-'}\n"
        f"Mevcut Kategori: {category} · Bölge: {region}{variety_hint}\n"
        f"Geçerli Kategoriler: {', '.join(PRIMARY_CATEGORIES)}\n"
        'JSON şeması (tam 5 farklı açı):\n'
        '{"title_tr":"doğal Türkçe başlık","category":"kategori","hooks":['
        '{"style":"Açı adı (ör. Çarpıcı Veri / Yanılgı Kırıcı / Perde Arkası / İkilem / Tarihsel İz)","title":"Türkçe video başlığı","hook":"ilk 3 sn vurucu konuşma cümlesi (10-22 kelime)","visual":"ilk 3 sn görsel önerisi (Türkçe)","sec":42}]}'
    )

    parsed, model_used = _call_editorial_llm(
        "fast_hooks",
        sys_prompt,
        user_prompt,
        max_tokens=1200,
        temperature=min(0.88, 0.58 + 0.08 * (salt % 4)),
    )

    raw_hooks = parsed.get("hooks") or parsed.get("approaches") or []
    if not isinstance(raw_hooks, list) or not raw_hooks:
        raise ValueError("Yerel AI modeli konu için açılış kancası listesi döndürmedi.")

    llm_title_tr = str(parsed.get("title_tr") or "").strip()[:140] or None
    llm_cat = str(parsed.get("category") or "").strip().lower()
    if llm_cat not in PRIMARY_CATEGORIES:
        llm_cat = None

    grounding = _extract_grounding_clause(clean_title, eff_summary, llm_cat or category)
    seen_hooks: set[str] = set()
    approaches: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_hooks[:5], start=1):
        if not isinstance(item, dict):
            continue
        hook_txt = str(item.get("hook") or item.get("opening_spoken_line") or item.get("hook_tr") or "").strip()
        if not (12 <= len(hook_txt) <= 280) or _BANNED_HOOK_CLICHES_RE.search(hook_txt):
            continue
        norm_key = hook_txt.casefold()
        if norm_key in seen_hooks:
            continue
        seen_hooks.add(norm_key)

        t_val = str(item.get("title") or llm_title_tr or clean_title).strip()[:140]
        vis_val = str(item.get("visual") or item.get("first_visual") or "").strip()[:300] or f"{t_val} açılış planı"
        style_lbl = str(item.get("style") or item.get("style_label_tr") or f"AI Açı {idx}").strip()[:48]
        dur = item.get("sec") or item.get("target_duration_sec")
        dur_int = int(dur) if isinstance(dur, (int, float)) and 20 <= int(dur) <= 90 else 42
        aid = f"llm_approach_{idx}"
        approaches.append(
            {
                "approach_id": aid,
                "angle_id": aid,
                "style": style_lbl,
                "style_label_tr": style_lbl,
                "title": t_val,
                "title_tr": t_val,
                "hook_tr": hook_txt,
                "opening_spoken_line": hook_txt,
                "first_visual": vis_val,
                "visual_plan": vis_val,
                "opening_question": f"{t_val}?",
                "promise": f"{dur_int} saniyede konunun somut boyutunu netleştirir.",
                "source_grounding": grounding,
                "target_duration_sec": dur_int,
                "format": "STORY_EPISODE" if (llm_cat or category) in ("gizem", "tarih") and idx == 5 else "SINGLE",
                "generator_mode": "local_llm",
                "model_name": model_used,
                "anti_repetition_adjusted": False,
            }
        )

    if len(approaches) < 2:
        raise ValueError("Yerel AI modeli yeterli özgün Türkçe kanca üretemedi.")

    return approaches[:5], llm_title_tr, llm_cat, model_used
