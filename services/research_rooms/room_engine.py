"""AI Research & Script Generation Engines for the 4 v7.0 Rooms.

Rooms:
1. trend_research    — Live Trend Radar + 5 viral hooks + grounded script
2. series_studio     — Series Bible + Character lock + Contiguous Episode N script
3. interactive_story — Social interactive choice episode + A/B/C choice tree + branch continuation
4. other_genres      — Spor / Magazin / Haber / Belgesel with Fact-Sheet source grounding

All rooms use Slot 1 (`director`) via `services.ai_providers.router_v7.director_chat`.
If the local/cloud director is offline/unreachable, they return a clean deterministic template
honestly tagged `ai_provider_used: "offline_template"` (NEVER pretending offline output came from an LLM
and NEVER silently calling a paid cloud provider!).
"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote_plus

import httpx

from services.ai_providers.router_v7 import CostGuardError, director_chat
from services.research_rooms.draft_vault import (
    VALID_OTHER_GENRES,
    get_script_draft,
    get_series_bible,
    save_script_draft,
    save_series_bible,
)
from vf_core.security import sanitize_untrusted_text, validate_outbound_url

OTHER_GENRES_CATALOG: dict[str, dict[str, Any]] = {
    "spor": {
        "id": "spor",
        "label_tr": "Spor",
        "subtitle_tr": "Maç analizi, taktik kırılım, sporcu hikâyeleri ve son dakika gelişmeleri",
        "default_studio": "realistic_video",
        "default_style": "social_media",
        "default_emotion": "heyecan",
        "rss_feeds": [
            "https://www.trthaber.com/spor_articles.rss",
            "https://feeds.bbci.co.uk/sport/rss.xml",
        ],
    },
    "magazin": {
        "id": "magazin",
        "label_tr": "Magazin",
        "subtitle_tr": "Sinema, kültür-sanat, popüler kültür ve kırmızı halı gündemi (tarafsız & kaynaklı)",
        "default_studio": "realistic_video",
        "default_style": "social_media",
        "default_emotion": "merak",
        "rss_feeds": [
            "https://www.trthaber.com/kultur_sanat_articles.rss",
            "https://feeds.bbci.co.uk/news/entertainment_and_arts/rss.xml",
        ],
    },
    "haber": {
        "id": "haber",
        "label_tr": "Haber",
        "subtitle_tr": "Güncel haber özeti — zorunlu Fact-Sheet kaynak doğrulaması ve sıfır uydurma istatistik",
        "default_studio": "realistic_video",
        "default_style": "documentary",
        "default_emotion": "kararli",
        "rss_feeds": [
            "https://www.trthaber.com/gundem_articles.rss",
            "https://feeds.bbci.co.uk/turkce/rss.xml",
        ],
    },
    "belgesel": {
        "id": "belgesel",
        "label_tr": "Belgesel",
        "subtitle_tr": "Bilim, tarih, doğa, gizem ve mühendislik mini belgeselleri (arşiv kaynaklı)",
        "default_studio": "realistic_video",
        "default_style": "documentary",
        "default_emotion": "dogal_anlatici",
        "rss_feeds": [
            "https://www.trthaber.com/bilim_teknoloji_articles.rss",
            "https://feeds.bbci.co.uk/news/science_and_environment/rss.xml",
        ],
    },
}


def _extract_json(text: str) -> dict[str, Any] | None:
    if not text:
        return None
    m = re.search(r"\{.*\}", text.strip(), flags=re.DOTALL)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _try_director_json(
    *,
    system_prompt: str,
    user_prompt: str,
    use_ai: bool = True,
    temperature: float = 0.6,
    max_tokens: int = 2600,
    http_client: httpx.Client | None = None,
) -> tuple[dict[str, Any] | None, str, str | None]:
    """Call Slot 1 Director AI cleanly.

    STRICT v7.1 RULE: When `use_ai=True`, NEVER silently degrade into a generic
    'offline_template' when LLM fails! Surface an honest error so the user never
    wastes GPU time rendering unrelated placeholder text.
    """
    if not use_ai:
        return None, "manual_skeleton", None
    try:
        res = director_chat(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            temperature=temperature,
            max_tokens=max_tokens,
            http_client=http_client,
        )
        raw_content = res.get("content") or ""
        parsed = _extract_json(raw_content)
        provider_tag = f"{res['provider_id']}:{res['model']}"
        if parsed is None and raw_content.strip():
            # Single strict JSON-repair retry before failing
            retry = director_chat(
                system_prompt="Return ONLY valid raw JSON matching the schema. No markdown fences, no commentary.",
                user_prompt=f"Convert/fix this into valid JSON:\n{raw_content[:3000]}",
                temperature=0.1,
                max_tokens=max_tokens,
                http_client=http_client,
            )
            parsed = _extract_json(retry.get("content") or "")
        if parsed is None:
            raise RuntimeError(
                f"Yönetmen AI ({provider_tag}) geçerli JSON senaryo döndürmedi. "
                "Model çıktısı yarım kaldı veya format bozuk — lütfen yeniden deneyin ya da başka model seçin."
            )
        return parsed, provider_tag, None
    except CostGuardError:
        raise
    except Exception as exc:
        raise RuntimeError(
            f"Yönetmen AI çalıştırılamadı ({str(exc)[:220]}). "
            "AI Motorları & Ayarlar sekmesinden kurulu bir model seçin (veya manuel yazmak için 'Aktif Yönetmen AI Desteği' kutusunu kapatın)."
        ) from exc


def _scene_count_for(duration_sec: int) -> tuple[int, float]:
    n = max(3, min(16, round(max(12, duration_sec) / 4.5)))
    return n, round(duration_sec / n, 2)


# ── ROOM 1: TREND ARAŞTIRMA ──


def generate_trend_script(
    *,
    topic: str,
    source_summary: str = "",
    source_url: str = "",
    selected_hook: str = "",
    category: str = "gundem",
    duration_sec: int = 35,
    language: str = "tr",
    aspect_ratio: str = "9:16",
    use_ai: bool = True,
    http_client: httpx.Client | None = None,
) -> dict[str, Any]:
    clean_topic, flags = sanitize_untrusted_text(topic, max_length=240)
    clean_sum, _ = sanitize_untrusted_text(source_summary, max_length=1200)
    n_scenes, each = _scene_count_for(duration_sec)

    sys_p = (
        "Sen ödüllü bir kısa video trend araştırmacısı ve senaristisin. SADECE geçerli JSON döndür. "
        'Anahtarlar: "title", "hook_3s", "hooks" (5 kısa alternatif kanca listesi), '
        '"recommended_studio" ("2d_animation"|"3d_animation"|"realistic_video"), "recommended_style", '
        f'"scenes" ({n_scenes} sahne: scene_index, duration_sec, narration_segment, visual_action [20-35 kelimelik SOMUT İngilizce sinematik görsel ve fiziksel hareket tarifi — sadece konuya ait ortam/nesne/aksiyon, belgesel/bilim konusunda alakasız insan portresi veya ceket/palto YAZMA, asla Türkçe yazma], '
        'camera_motion [English], emotion ["dogal_anlatici"|"merak"|"heyecan"|"gerilim"|"hayranlik"|"kararli"], sfx_cue ["impact"|"whoosh"|"riser"|"pop"|"paper_flip"|"sub_drop"|"camera_shutter"]). '
        "Slayt gösterisi yazma; her sahne doğrudan o sahnenin narration_segment metnini görselleştirmeli."
    )
    usr_p = (
        f"Trend Konusu: {clean_topic}\nKategori: {category}\nDil: {language}\nSüre: {duration_sec} sn ({n_scenes} sahne)\n"
        f"Seçili Kanca: {selected_hook}\nKaynak Özeti: {clean_sum}\n"
        "Önemli: Sadece verilen kaynak bilgilerine dayan; uydurma istatistik veya sahte rakam ekleme."
    )
    data, provider_used, warning = _try_director_json(
        system_prompt=sys_p, user_prompt=usr_p, use_ai=use_ai, http_client=http_client
    )

    if data is None or not isinstance(data.get("scenes"), list) or len(data["scenes"]) < 2:
        hook = selected_hook or f"{clean_topic} hakkında çoğu kişinin gözden kaçırdığı kritik ayrıntı."
        hooks = [
            hook,
            f"3 saniyede {clean_topic}: perde arkasında gerçekten ne oldu?",
            f"{clean_topic} neden bir anda herkesin gündemine oturdu?",
            f"Bu tek detay {clean_topic} hikâyesini tamamen değiştiriyor.",
            f"{clean_topic} konusunda bilmeniz gereken 3 net gerçek.",
        ]
        scenes = [
            {
                "scene_index": i,
                "duration_sec": each,
                "narration_segment": (
                    hook
                    if i == 0
                    else f"{clean_topic} için {i + 1}. aşamada olayın ana kırılma noktası netleşiyor."
                    if i < n_scenes - 1
                    else "Peki siz bu gelişme hakkında ne düşünüyorsunuz? Yorumlarda yazın."
                ),
                "visual_action": f"cinematic live motion shot illustrating {clean_topic}, dynamic environmental motion, scene {i + 1}",
                "camera_motion": "energetic push-in" if i == 0 else "smooth tracking follow",
                "emotion": "merak" if i == 0 else "dogal_anlatici",
                "sfx_cue": "impact" if i == 0 else ("sub_drop" if i == n_scenes - 1 else "whoosh"),
                "speaker": "Anlatıcı",
            }
            for i in range(n_scenes)
        ]
        data = {
            "title": clean_topic[:120],
            "hook_3s": hook,
            "hooks": hooks,
            "recommended_studio": "realistic_video",
            "recommended_style": "social_media",
            "scenes": scenes,
        }

    warnings = list(flags)
    if warning:
        warnings.append(warning)
    fact_sheet = {
        "sources": [{"title": clean_topic, "url": source_url, "snippet": clean_sum[:400]}] if (clean_sum or source_url) else [],
        "verified_claims": [clean_sum[:260]] if clean_sum else [],
        "grounding_warnings": warnings,
    }
    draft = save_script_draft(
        {
            "room_type": "trend_research",
            "sub_genre": category,
            "title": data.get("title") or clean_topic,
            "hook_3s": data.get("hook_3s") or selected_hook,
            "language": language,
            "target_duration_sec": duration_sec,
            "aspect_ratio": aspect_ratio,
            "recommended_studio": data.get("recommended_studio") or "realistic_video",
            "recommended_style": data.get("recommended_style") or "social_media",
            "scenes": data.get("scenes") or [],
            "fact_sheet": fact_sheet,
            "ai_provider_used": provider_used,
            "status": "ready_for_production",
        }
    )
    return {"draft": draft, "hooks": data.get("hooks") or [draft["hook_3s"]], "ai_provider_used": provider_used, "warning": warning}


# ── ROOM 2: DİZİ STÜDYOSU ──


def generate_series_bible_ai(
    *,
    premise: str,
    genre: str = "gerilim_gizem",
    visual_studio: str = "realistic_video",
    visual_style: str = "cinematic_short",
    language: str = "tr",
    use_ai: bool = True,
    http_client: httpx.Client | None = None,
) -> dict[str, Any]:
    clean_premise, _ = sanitize_untrusted_text(premise, max_length=600)
    sys_p = (
        "Sen deneyimli bir dizi showrunner'ısın. SADECE geçerli JSON döndür: "
        '"title", "logline", "world_rules", "season_arc", '
        '"characters" (2-4 karakter: name, role, appearance_en [İngilizce tutarlı görsel tarif], voice_hint).'
    )
    usr_p = f"Dizi Fikri: {clean_premise}\nTür: {genre}\nGörsel Stüdyo: {visual_studio}/{visual_style}\nDil: {language}"
    data, provider_used, warning = _try_director_json(
        system_prompt=sys_p, user_prompt=usr_p, use_ai=use_ai, http_client=http_client
    )
    if data is None:
        data = {
            "title": clean_premise[:80] or "Gece Frekansı",
            "logline": f"{clean_premise} etrafında şekillenen yüksek tempolu kısa bölüm dizisi.",
            "world_rules": "Her bölüm 35-60 saniye sürer, tutarlı karakter görünümü ve gerilimli finalle biter.",
            "season_arc": "1. Bölüm gizemi açar, 2-4. Bölümler sırrı derinleştirir, 5. Bölüm büyük yüzleşmeyi getirir.",
            "characters": [
                {
                    "name": "Defne",
                    "role": "Başrol",
                    "appearance_en": "Turkish woman late 20s, dark wavy hair, navy trench coat, sharp determined eyes",
                    "voice_hint": "tr_voxcpm2_hikaye_kadin",
                },
                {
                    "name": "Kerem",
                    "role": "Gizemli Ortak",
                    "appearance_en": "Turkish man early 30s, short dark beard, charcoal wool jacket, calm intense gaze",
                    "voice_hint": "tr_voxcpm2_sinema_gerilim",
                },
            ],
        }
    bible = save_series_bible(
        {
            "title": data.get("title") or clean_premise[:80],
            "genre": genre,
            "logline": data.get("logline") or clean_premise,
            "world_rules": data.get("world_rules") or "",
            "season_arc": data.get("season_arc") or "",
            "visual_studio": visual_studio,
            "visual_style": visual_style,
            "language": language,
            "characters": data.get("characters") or [],
        }
    )
    return {"series": bible, "ai_provider_used": provider_used, "warning": warning}


def generate_series_episode_script(
    *,
    series_id: str,
    episode_number: int = 1,
    episode_focus: str = "",
    recap_from_prev: str = "",
    duration_sec: int = 45,
    aspect_ratio: str = "9:16",
    use_ai: bool = True,
    http_client: httpx.Client | None = None,
) -> dict[str, Any]:
    bible = get_series_bible(series_id)
    if bible is None:
        raise ValueError(f"Dizi bulunamadı: {series_id}")
    n_scenes, each = _scene_count_for(duration_sec)
    char_block = json.dumps(bible.get("characters") or [], ensure_ascii=False)
    sys_p = (
        "Sen bir kısa format dizi senaristisin. SADECE geçerli JSON döndür: "
        '"episode_title", "hook_3s", "cliffhanger_to_next", "continuity_notes", '
        f'"scenes" ({n_scenes} sahne: scene_index, duration_sec, speaker, narration_segment, visual_action [English with character appearance consistency], camera_motion, emotion, sfx_cue).'
    )
    usr_p = (
        f"Dizi: {bible['title']} ({bible['genre']})\nÖzet: {bible['logline']}\nEvren: {bible['world_rules']}\n"
        f"Karakterler: {char_block}\nBölüm No: {episode_number}\nÖnceki Bölüm Özeti: {recap_from_prev}\n"
        f"Bu Bölümün Odağı: {episode_focus or 'Hikâyeyi bir sonraki gerilim eşiğine taşı'}\nSüre: {duration_sec} sn"
    )
    data, provider_used, warning = _try_director_json(
        system_prompt=sys_p, user_prompt=usr_p, use_ai=use_ai, http_client=http_client
    )
    if data is None or not isinstance(data.get("scenes"), list) or len(data["scenes"]) < 2:
        ep_title = f"{bible['title']} — Bölüm {episode_number}"
        lead = (bible.get("characters") or [{"name": "Başrol", "appearance_en": "determined protagonist"}])[0]
        scenes = [
            {
                "scene_index": i,
                "duration_sec": each,
                "speaker": lead.get("name") or "Anlatıcı",
                "narration_segment": (
                    f"{bible['title']} {episode_number}. bölüm başlıyor: {episode_focus or 'o gece her şey değişti.'}"
                    if i == 0
                    else (
                        "Tam kapı açılırken duyulan ses bütün planı altüst etti — devamı sonraki bölümde!"
                        if i == n_scenes - 1
                        else f"Sahne {i + 1}: yeni bir ipucu gizemi daha da derinleştiriyor."
                    )
                ),
                "visual_action": f"{lead.get('appearance_en', 'protagonist')}, dramatic continuous motion scene {i + 1} for {bible['title']}",
                "camera_motion": "slow dramatic push-in" if i % 2 == 0 else "smooth tracking arc",
                "emotion": "gerilim" if i >= n_scenes - 2 else "gizem",
                "sfx_cue": "riser" if i == n_scenes - 2 else ("sub_drop" if i == n_scenes - 1 else "whoosh"),
            }
            for i in range(n_scenes)
        ]
        data = {
            "episode_title": ep_title,
            "hook_3s": scenes[0]["narration_segment"],
            "cliffhanger_to_next": "Gizemli figürün gerçek kimliği bir sonraki bölümde açığa çıkacak.",
            "continuity_notes": f"Bölüm {episode_number} sonunda gerilim zirvede bırakıldı.",
            "scenes": scenes,
        }

    draft = save_script_draft(
        {
            "room_type": "series_studio",
            "sub_genre": bible.get("genre") or "dizi",
            "title": data.get("episode_title") or f"{bible['title']} — Bölüm {episode_number}",
            "hook_3s": data.get("hook_3s") or "",
            "language": bible.get("language") or "tr",
            "target_duration_sec": duration_sec,
            "aspect_ratio": aspect_ratio,
            "recommended_studio": bible.get("visual_studio") or "realistic_video",
            "recommended_style": bible.get("visual_style") or "cinematic_short",
            "scenes": data.get("scenes") or [],
            "characters": bible.get("characters") or [],
            "series_meta": {
                "series_id": series_id,
                "series_title": bible["title"],
                "season_number": 1,
                "episode_number": episode_number,
                "recap_from_prev": recap_from_prev,
                "cliffhanger_to_next": data.get("cliffhanger_to_next") or "",
                "continuity_notes": data.get("continuity_notes") or "",
            },
            "ai_provider_used": provider_used,
            "status": "ready_for_production",
        }
    )
    ep_ids = list(bible.get("episode_ids") or [])
    if draft["id"] not in ep_ids:
        ep_ids.append(draft["id"])
        save_series_bible({**bible, "episode_ids": ep_ids})
    return {"draft": draft, "series": get_series_bible(series_id), "ai_provider_used": provider_used, "warning": warning}


# ── ROOM 3: İNTERAKTİF HİKÂYE (SOSYAL SEÇİMLİ BÖLÜM + SEÇİM AĞACI) ──


def generate_interactive_episode(
    *,
    premise: str,
    genre: str = "gizem_macera",
    choice_count: int = 2,
    duration_sec: int = 40,
    language: str = "tr",
    aspect_ratio: str = "9:16",
    visual_studio: str = "3d_animation",
    visual_style: str = "cinematic_cgi",
    parent_draft_id: str | None = None,
    chosen_branch_label: str = "",
    use_ai: bool = True,
    http_client: httpx.Client | None = None,
) -> dict[str, Any]:
    clean_premise, _ = sanitize_untrusted_text(premise, max_length=600)
    k_choices = 3 if int(choice_count) >= 3 else 2
    n_scenes, each = _scene_count_for(duration_sec)
    keys = ["A", "B", "C"][:k_choices]

    sys_p = (
        "Sen TikTok/Reels/Shorts için izleyici yorumlarıyla yönlenen interaktif hikâye yazarısın. "
        "SADECE geçerli JSON döndür: "
        '"title", "hook_3s", "cliffhanger_prompt", "voting_question", '
        f'"choices" ({k_choices} adet: key [{"/".join(keys)}], label, consequence_summary, next_episode_hook), '
        f'"scenes" ({n_scenes} sahne: scene_index, duration_sec, narration_segment, visual_action [English motion], camera_motion, emotion, sfx_cue). '
        "Son sahne izleyiciyi kesin bir ikilemle baş başa bırakmalı ve yorumlarda A/B (veya C) seçmeye çağırmalı."
    )
    usr_p = (
        f"Hikâye Konusu: {clean_premise}\nTür: {genre}\nDil: {language}\nSüre: {duration_sec} sn\n"
        f"Önceki Bölümden Kazanan Seçim: {chosen_branch_label or 'İlk bölüm (kök düğüm)'}"
    )
    data, provider_used, warning = _try_director_json(
        system_prompt=sys_p, user_prompt=usr_p, use_ai=use_ai, http_client=http_client
    )
    if data is None or not isinstance(data.get("scenes"), list) or len(data["scenes"]) < 2:
        choices = [
            {
                "key": "A",
                "label": "Kilitli metal kapıyı hemen aç ve içeri gir",
                "consequence_summary": "Riskli ama sırrı doğrudan ortaya çıkaracak cesur hamle.",
                "next_episode_hook": "Kapı açıldığında içeriden beklenmedik bir sinyal yükselir.",
                "vote_count": 0,
            },
            {
                "key": "B",
                "label": "Gölgelerde saklanıp yaklaşan kişiyi takip et",
                "consequence_summary": "Sessiz ve stratejik; arkasındaki büyük planı görme şansı.",
                "next_episode_hook": "Takip sırasında ikinci bir gizli karakter ortaya çıkar.",
                "vote_count": 0,
            },
        ]
        if k_choices == 3:
            choices.append(
                {
                    "key": "C",
                    "label": "Acil yardım çağrısı gönderip tuzağı boz",
                    "consequence_summary": "Dışarıdan destek çağırır ama zaman baskısını artırır.",
                    "next_episode_hook": "Çağrıya cevap veren kişi tanıdık bir sese sahiptir.",
                    "vote_count": 0,
                }
            )
        voting_q = f"Sen olsan hangisini seçerdin? Yorumlara {' veya '.join(keys)} yaz!"
        scenes = [
            {
                "scene_index": i,
                "duration_sec": each,
                "narration_segment": (
                    f"{clean_premise}: Kararın bu hikâyenin kaderini belirleyecek!"
                    if i == 0
                    else (
                        f"Zaman doluyor! {voting_q}"
                        if i == n_scenes - 1
                        else f"Gerilim artarken ({i + 1}. sahne) yeni bir tehlike beliriyor."
                    )
                ),
                "visual_action": f"interactive branching adventure motion shot: {clean_premise}, dramatic dynamic framing scene {i + 1}",
                "camera_motion": "dramatic push-in" if i == n_scenes - 1 else "smooth cinematic tracking",
                "emotion": "gerilim" if i >= n_scenes - 2 else "merak",
                "sfx_cue": "sub_drop" if i == n_scenes - 1 else ("riser" if i == n_scenes - 2 else "whoosh"),
                "speaker": "Anlatıcı",
            }
            for i in range(n_scenes)
        ]
        data = {
            "title": (f"{clean_premise[:75]} — Devam ({chosen_branch_label[:24]})" if chosen_branch_label else clean_premise[:100]),
            "hook_3s": scenes[0]["narration_segment"],
            "cliffhanger_prompt": "İki kritik yol önünde duruyor.",
            "voting_question": voting_q,
            "choices": choices,
            "scenes": scenes,
        }

    normalized_choices = []
    for idx, ch in enumerate((data.get("choices") or [])[:k_choices]):
        if not isinstance(ch, dict):
            continue
        normalized_choices.append(
            {
                "key": str(ch.get("key") or keys[idx]).upper()[:1],
                "label": str(ch.get("label") or f"Seçenek {keys[idx]}"),
                "consequence_summary": str(ch.get("consequence_summary") or ""),
                "next_episode_hook": str(ch.get("next_episode_hook") or ""),
                "vote_count": int(ch.get("vote_count") or 0),
                "child_draft_id": ch.get("child_draft_id"),
            }
        )

    depth = 1
    if parent_draft_id:
        parent = get_script_draft(parent_draft_id)
        if parent and isinstance(parent.get("interactive_tree"), dict):
            depth = int(parent["interactive_tree"].get("depth") or 1) + 1

    draft = save_script_draft(
        {
            "room_type": "interactive_story",
            "sub_genre": genre,
            "title": data.get("title") or clean_premise[:100],
            "hook_3s": data.get("hook_3s") or "",
            "language": language,
            "target_duration_sec": duration_sec,
            "aspect_ratio": aspect_ratio,
            "recommended_studio": visual_studio,
            "recommended_style": visual_style,
            "scenes": data.get("scenes") or [],
            "interactive_tree": {
                "parent_draft_id": parent_draft_id,
                "chosen_branch_label": chosen_branch_label,
                "depth": depth,
                "episode_title": data.get("title") or clean_premise[:100],
                "cliffhanger_prompt": data.get("cliffhanger_prompt") or "",
                "voting_question": data.get("voting_question") or "Yorumlarda A mı B mi yaz!",
                "choices": normalized_choices,
                "winning_choice_key": None,
            },
            "ai_provider_used": provider_used,
            "status": "ready_for_production",
        }
    )
    return {"draft": draft, "ai_provider_used": provider_used, "warning": warning}


def continue_interactive_branch(
    *,
    parent_draft_id: str,
    winning_choice_key: str,
    duration_sec: int = 40,
    use_ai: bool = True,
    http_client: httpx.Client | None = None,
) -> dict[str, Any]:
    parent = get_script_draft(parent_draft_id)
    if parent is None:
        raise ValueError(f"Üst interaktif bölüm bulunamadı: {parent_draft_id}")
    tree = dict(parent.get("interactive_tree") or {})
    choices = list(tree.get("choices") or [])
    key_up = winning_choice_key.strip().upper()
    chosen = next((c for c in choices if str(c.get("key") or "").upper() == key_up), None)
    if chosen is None:
        raise ValueError(f"Geçersiz seçim anahtarı: {winning_choice_key}")

    premise = (
        f"Önceki bölüm '{parent['title']}' sonrasında izleyiciler '{key_up}: {chosen['label']}' yolunu seçti. "
        f"Sonuç: {chosen.get('consequence_summary') or ''} — {chosen.get('next_episode_hook') or ''}"
    )
    res = generate_interactive_episode(
        premise=premise,
        genre=str(parent.get("sub_genre") or "gizem_macera"),
        choice_count=len(choices) or 2,
        duration_sec=duration_sec,
        language=str(parent.get("language") or "tr"),
        aspect_ratio=str(parent.get("aspect_ratio") or "9:16"),
        visual_studio=str(parent.get("recommended_studio") or "3d_animation"),
        visual_style=str(parent.get("recommended_style") or "cinematic_cgi"),
        parent_draft_id=parent_draft_id,
        chosen_branch_label=f"{key_up}: {chosen['label']}",
        use_ai=use_ai,
        http_client=http_client,
    )
    # Link child node onto parent choice tree
    chosen["child_draft_id"] = res["draft"]["id"]
    tree["winning_choice_key"] = key_up
    tree["choices"] = choices
    save_script_draft({**parent, "interactive_tree": tree})
    return res


# ── ROOM 4: DİĞER TÜRLER (SPOR / MAGAZİN / HABER / BELGESEL + FACT-SHEET) ──


def fetch_genre_fact_sheet(
    *,
    genre: str,
    topic: str,
    user_notes: str = "",
    allow_live_network: bool = True,
    http_client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Gather real RSS/Wikipedia source snippets for Spor/Magazin/Haber/Belgesel grounding."""
    g = genre.strip().lower()
    if g not in VALID_OTHER_GENRES:
        raise ValueError(f"Geçersiz tür: {genre}. Geçerli: {VALID_OTHER_GENRES}")

    clean_topic, flags = sanitize_untrusted_text(topic, max_length=240)
    clean_notes, n_flags = sanitize_untrusted_text(user_notes, max_length=2000)
    sources: list[dict[str, Any]] = []
    warnings: list[str] = [*flags, *n_flags]

    if clean_notes:
        sources.append(
            {
                "title": "Kullanıcı Kaynak Notu",
                "url": "",
                "published_at": datetime.now(UTC).isoformat(),
                "snippet": clean_notes[:500],
            }
        )

    if allow_live_network and clean_topic:
        c = http_client if http_client is not None else httpx.Client(timeout=8.0, follow_redirects=True)
        try:
            # 1. Wikipedia TR / EN summary lookup for encyclopedic facts (especially Belgesel / Spor / Magazin)
            wiki_url = f"https://tr.wikipedia.org/api/rest_v1/page/summary/{quote_plus(clean_topic.replace(' ', '_'))}"
            try:
                validate_outbound_url(wiki_url, allow_local_service=False, allowed_hosts={"tr.wikipedia.org"})
                rw = c.get(wiki_url, headers={"User-Agent": "ViralFactoryStudio/7.0"})
                if rw.status_code == 200:
                    wj = rw.json()
                    ext = str(wj.get("extract") or "").strip()
                    if ext:
                        sources.append(
                            {
                                "title": f"Wikipedia TR: {wj.get('title') or clean_topic}",
                                "url": str(((wj.get("content_urls") or {}).get("desktop") or {}).get("page") or wiki_url),
                                "published_at": datetime.now(UTC).isoformat(),
                                "snippet": ext[:550],
                            }
                        )
            except Exception:
                pass

            # 2. Genre RSS feed scan matching topic keywords
            tokens = [t.lower() for t in re.findall(r"[A-Za-zÇĞİÖŞÜçğıöşü0-9]{3,}", clean_topic)]
            for feed_url in OTHER_GENRES_CATALOG[g]["rss_feeds"]:
                try:
                    validate_outbound_url(feed_url, allow_local_service=False)
                    rf = c.get(feed_url, headers={"User-Agent": "ViralFactoryStudio/7.0"})
                    if rf.status_code != 200:
                        continue
                    root = ET.fromstring(rf.text)
                    for item in root.findall(".//item")[:25]:
                        t_txt = (item.findtext("title") or "").strip()
                        d_txt = re.sub(r"<[^>]+>", " ", (item.findtext("description") or "")).strip()
                        l_txt = (item.findtext("link") or "").strip()
                        p_txt = (item.findtext("pubDate") or "").strip()
                        hay = f"{t_txt} {d_txt}".lower()
                        if not tokens or any(tok in hay for tok in tokens[:4]):
                            sources.append(
                                {
                                    "title": t_txt[:180],
                                    "url": l_txt[:300],
                                    "published_at": p_txt[:80],
                                    "snippet": d_txt[:400],
                                }
                            )
                            if len(sources) >= 5:
                                break
                except Exception:
                    continue
        finally:
            if http_client is None:
                c.close()

    if not sources:
        warnings.append(
            "Doğrulanmış canlı dış kaynak bulunamadı. Haber/Spor/Belgesel içeriğinde tarih, skor veya istatistikleri yayınlamadan önce doğrulayın."
        )

    verified_claims = [s["snippet"][:220] for s in sources if s.get("snippet")][:5]
    return {
        "genre": g,
        "topic": clean_topic,
        "sources": sources[:6],
        "verified_claims": verified_claims,
        "grounding_warnings": warnings,
        "fetched_at_utc": datetime.now(UTC).isoformat(),
    }


def generate_other_genre_script(
    *,
    genre: str,
    topic: str,
    fact_sheet: dict[str, Any] | None = None,
    user_notes: str = "",
    duration_sec: int = 45,
    language: str = "tr",
    aspect_ratio: str = "9:16",
    use_ai: bool = True,
    allow_live_network: bool = True,
    http_client: httpx.Client | None = None,
) -> dict[str, Any]:
    g = genre.strip().lower()
    if g not in VALID_OTHER_GENRES:
        raise ValueError(f"Geçersiz tür: {genre}. Geçerli: {VALID_OTHER_GENRES}")

    meta = OTHER_GENRES_CATALOG[g]
    fs = fact_sheet or fetch_genre_fact_sheet(
        genre=g,
        topic=topic,
        user_notes=user_notes,
        allow_live_network=allow_live_network,
        http_client=http_client,
    )
    clean_topic, _ = sanitize_untrusted_text(topic, max_length=240)
    n_scenes, each = _scene_count_for(duration_sec)
    claims_text = "\n".join(f"- {c}" for c in (fs.get("verified_claims") or [])) or "(Kullanıcı konusu; harici kaynak eklenmemiş)"

    genre_guidance = {
        "spor": "Yüksek tempolu spor spikeri ve taktik analiz üslubu kullan. Sadece Fact-Sheet'teki skor/bilgilere dayan.",
        "magazin": "Akıcı, merak uyandırıcı ama kesinlikle iftirasız, doğrulanabilir popüler kültür/magazin üslubu kullan.",
        "haber": "Tarafsız, net, kaynak gösteren haber bülteni üslubu kullan. Asla doğrulanmamış sayı/tarih uydurma.",
        "belgesel": "Sinematik, derinlikli mini-belgesel anlatımı (Kanca -> Bağlam -> Keşif -> Kırılma -> Final) kullan.",
    }[g]

    sys_p = (
        f"Sen uzman bir {meta['label_tr']} video editörü ve senaristisin. {genre_guidance} "
        'SADECE geçerli JSON döndür: "title", "hook_3s", '
        f'"scenes" ({n_scenes} sahne: scene_index, duration_sec, narration_segment, visual_action [20-35 kelimelik SOMUT İngilizce hareketli sahne/ortam tarifi — konudaki gerçek mekân/olay/nesneleri göster, alakasız iç mekân portresi ekleme], camera_motion [English], emotion, sfx_cue).'
    )
    usr_p = (
        f"Tür: {meta['label_tr']}\nKonu: {clean_topic}\nDil: {language}\nSüre: {duration_sec} sn ({n_scenes} sahne)\n"
        f"Doğrulanmış Fact-Sheet Bilgileri:\n{claims_text}"
    )
    data, provider_used, warning = _try_director_json(
        system_prompt=sys_p, user_prompt=usr_p, use_ai=use_ai, http_client=http_client
    )
    if data is None or not isinstance(data.get("scenes"), list) or len(data["scenes"]) < 2:
        first_claim = (fs.get("verified_claims") or [f"{clean_topic} gündemdeki yerini koruyor."])[0]
        scenes = [
            {
                "scene_index": i,
                "duration_sec": each,
                "narration_segment": (
                    f"{meta['label_tr']} dosyası: {clean_topic} hakkında öne çıkan en kritik gelişme."
                    if i == 0
                    else (
                        first_claim[:170]
                        if i == 1
                        else (
                            f"{clean_topic} konusunda yeni gelişmeler geldikçe aktarmaya devam edeceğiz."
                            if i == n_scenes - 1
                            else f"{meta['label_tr']} perspektifinden {i + 1}. aşama değerlendirmesi."
                        )
                    )
                ),
                "visual_action": f"broadcast {g} live-action video motion scene illustrating {clean_topic}, crisp cinematic camera movement, shot {i + 1}",
                "camera_motion": "steady broadcast dolly push-in",
                "emotion": meta["default_emotion"],
                "sfx_cue": "paper_flip" if g in ("haber", "belgesel") and i == 1 else ("impact" if i == 0 else "whoosh"),
                "speaker": "Anlatıcı",
            }
            for i in range(n_scenes)
        ]
        data = {"title": f"[{meta['label_tr']}] {clean_topic[:100]}", "hook_3s": scenes[0]["narration_segment"], "scenes": scenes}

    if warning:
        fs = {**fs, "grounding_warnings": [*(fs.get("grounding_warnings") or []), warning]}

    draft = save_script_draft(
        {
            "room_type": "other_genres",
            "sub_genre": g,
            "title": data.get("title") or clean_topic,
            "hook_3s": data.get("hook_3s") or "",
            "language": language,
            "target_duration_sec": duration_sec,
            "aspect_ratio": aspect_ratio,
            "recommended_studio": meta["default_studio"],
            "recommended_style": meta["default_style"],
            "scenes": data.get("scenes") or [],
            "fact_sheet": fs,
            "ai_provider_used": provider_used,
            "status": "ready_for_production",
        }
    )
    return {"draft": draft, "fact_sheet": fs, "ai_provider_used": provider_used, "warning": warning}


# ── ROOM 5: ÇİZGİ FİLM STÜDYOSU (KARAKTERLER ARASI TAM DİYALOG) ──

CARTOON_CHAR_COLORS = ("#0A84FF", "#FF9F0A", "#30D158", "#BF5AF2", "#FF375F", "#64D2FF")

CARTOON_STYLE_PRESETS: dict[str, dict[str, Any]] = {
    "cartoon": {
        "id": "cartoon",
        "label_tr": "2D Çizgi Film",
        "studio": "2d_animation",
        "style": "cartoon",
        "desc_tr": "Canlı renkler, yumuşak hatlar, klasik/modern çizgi film oyunculuğu",
    },
    "anime": {
        "id": "anime",
        "label_tr": "Anime",
        "studio": "2d_animation",
        "style": "anime",
        "desc_tr": "Dinamik anime kareleme, ifade gücü yüksek karakterler",
    },
    "kids_story": {
        "id": "kids_story",
        "label_tr": "Çocuk Masalı",
        "studio": "2d_animation",
        "style": "kids_story",
        "desc_tr": "Sıcak masalsı renkler, sevimli karakterler ve eğitici diyaloglar",
    },
    "hand_drawn": {
        "id": "hand_drawn",
        "label_tr": "El Çizimi",
        "studio": "2d_animation",
        "style": "hand_drawn",
        "desc_tr": "Kâğıt dokulu kalem/guaj el çizimi estetiği",
    },
    "comic": {
        "id": "comic",
        "label_tr": "Çizgi Roman",
        "studio": "2d_animation",
        "style": "comic",
        "desc_tr": "Keskin mürekkep hatları ve dinamik aksiyon kadrajı",
    },
    "watercolor": {
        "id": "watercolor",
        "label_tr": "Suluboya",
        "studio": "2d_animation",
        "style": "watercolor",
        "desc_tr": "Sanatsal suluboya pigment dokulu hikâye anlatımı",
    },
    "stylized_3d": {
        "id": "stylized_3d",
        "label_tr": "Stilize 3D Çizgi Film",
        "studio": "3d_animation",
        "style": "stylized_3d",
        "desc_tr": "Pixar/DreamWorks esintili stilize 3D görünümlü animasyon",
    },
    "claymation": {
        "id": "claymation",
        "label_tr": "Claymation (Kil)",
        "studio": "3d_animation",
        "style": "claymation",
        "desc_tr": "Dokunsal el yapımı kil karakter animasyonu",
    },
    "stop_motion": {
        "id": "stop_motion",
        "label_tr": "Stop Motion",
        "studio": "3d_animation",
        "style": "stop_motion",
        "desc_tr": "Minyatür set atmosferinde el işçiliği stop-motion",
    },
}


def generate_cartoon_script(
    *,
    premise: str,
    cartoon_style: str = "cartoon",
    age_tone: str = "macera_komedi",
    duration_sec: int = 45,
    language: str = "tr",
    aspect_ratio: str = "9:16",
    characters_override: list[dict[str, Any]] | None = None,
    use_ai: bool = True,
    http_client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Generate a full Cartoon episode draft with cast voice profiles and explicit multi-character dialogues."""
    from services.voice.catalog_v7 import list_unified_voice_catalog

    clean_premise, _ = sanitize_untrusted_text(premise, max_length=700)
    preset = CARTOON_STYLE_PRESETS.get(cartoon_style) or CARTOON_STYLE_PRESETS["cartoon"]
    n_scenes, each = _scene_count_for(duration_sec)
    n_scenes = max(3, min(10, n_scenes))

    # Pick distinct default voices from local/cloud catalog for characters
    cat_voices = list_unified_voice_catalog(None, include_cloud_live=False).get("voices") or []
    voice_pool = [v["voice_key"] for v in cat_voices if v.get("voice_key")] or [
        "local:tr_voxcpm2_hikaye_kadin",
        "local:tr_voxcpm2_belgesel_erkek",
        "local:tr_voxcpm2_sinema_gerilim",
        "local:tr_voxcpm2_enerjik_viral",
    ]
    # Reorder so diverse tones come first
    preferred_order = [
        "local:tr_voxcpm2_hikaye_kadin",
        "local:tr_voxcpm2_belgesel_erkek",
        "local:tr_voxcpm2_enerjik_viral",
        "local:tr_voxcpm2_sinema_gerilim",
        "local:tr_voxcpm2_sicak_sohbet",
    ]
    ordered_pool = [k for k in preferred_order if k in voice_pool] + [k for k in voice_pool if k not in preferred_order]

    char_hint = ""
    if characters_override:
        char_hint = f"\nKullanıcı Tarafından Tanımlanan Karakterler (bunları koru): {json.dumps(characters_override, ensure_ascii=False)}"

    sys_p = (
        "Sen deneyimli bir çizgi film senaristi ve animasyon yönetmenisin. Karakterler arasında canlı, "
        "akıcı ve eğlenceli karşılıklı diyaloglar yaz. SADECE geçerli JSON döndür: "
        '"title", "hook_3s", '
        '"characters" (2-4 karakter: name, role, appearance_en [İngilizce çizgi film karakter görünümü], personality_tr, default_emotion), '
        f'"scenes" ({n_scenes} sahne: scene_index, duration_sec, visual_action [20-35 kelimelik SOMUT İngilizce animasyon hareketi ve mekân tarifi], '
        'setting_en, camera_motion [English], sfx_cue ["pop"|"whoosh"|"impact"|"riser"|"sub_drop"], characters_in_scene [karakter adları], '
        'dialogues [her sahnede karakterler arasında 2-4 kısa, duygulu replik: {"speaker": "KarakterAdı", "text": "Konuşma repliği", "emotion": "heyecan|merak|mizah|uzgunluk|kizgin|nese|sicak_samimi", "pause_after_ms": 180}]).'
    )
    usr_p = (
        f"Çizgi Film Konusu: {clean_premise}\nStil: {preset['label_tr']} ({preset['studio']})\n"
        f"Ton / Hedef: {age_tone}\nDil: {language}\nSüre: {duration_sec} sn ({n_scenes} sahne){char_hint}"
    )
    data, provider_used, warning = _try_director_json(
        system_prompt=sys_p, user_prompt=usr_p, use_ai=use_ai, max_tokens=3000, http_client=http_client
    )

    if data is None or not isinstance(data.get("scenes"), list) or len(data["scenes"]) < 2:
        default_chars = characters_override or [
            {
                "name": "Elif",
                "role": "Meraklı Kâşif",
                "appearance_en": "cheerful young girl cartoon character in bright yellow raincoat, round glasses, brown twin buns",
                "personality_tr": "Enerjik, pratik zekâlı, korkusuz",
                "default_emotion": "heyecan",
            },
            {
                "name": "Arda",
                "role": "Sevimli Yol Arkadaşı",
                "appearance_en": "funny boy cartoon character in teal hoodie, oversized backpack, spiky messy hair, wide expressive eyes",
                "personality_tr": "Esprili, biraz telaşlı ama sadık",
                "default_emotion": "mizah",
            },
        ]
        c0 = default_chars[0]["name"]
        c1 = default_chars[1]["name"] if len(default_chars) > 1 else c0
        scenes_sk: list[dict[str, Any]] = []
        for i in range(n_scenes):
            if i == 0:
                d_lines = [
                    {"speaker": c0, "text": f"Bak {c1}! {clean_premise[:65]} tam önümüzde!", "emotion": "heyecan", "pause_after_ms": 180},
                    {"speaker": c1, "text": "Bir saniye, bunun gerçekten iyi bir fikir olduğuna emin misin?", "emotion": "mizah", "pause_after_ms": 200},
                ]
            elif i == n_scenes - 1:
                d_lines = [
                    {"speaker": c1, "text": "Vay canına, başardık! Kimse buna inanmayacak!", "emotion": "nese", "pause_after_ms": 180},
                    {"speaker": c0, "text": "Sıradaki macera şimdiden çağırıyor, hazır mısın?", "emotion": "heyecan", "pause_after_ms": 180},
                ]
            else:
                d_lines = [
                    {"speaker": c0, "text": f"Buradaki ipucunu gördün mü? Tam {i + 1}. aşamadayız.", "emotion": "merak", "pause_after_ms": 180},
                    {"speaker": c1, "text": "İşte şimdi işler iyice ilginçleşmeye başladı!", "emotion": "heyecan", "pause_after_ms": 180},
                ]
            scenes_sk.append(
                {
                    "scene_index": i,
                    "duration_sec": each,
                    "visual_action": f"expressive animated cartoon scene {i + 1}, {c0} and {c1} reacting dynamically in colorful world matching {clean_premise[:80]}",
                    "setting_en": "vibrant colorful cartoon environment",
                    "camera_motion": "lively smooth tracking shot",
                    "sfx_cue": "pop" if i == 0 else ("sub_drop" if i == n_scenes - 1 else "whoosh"),
                    "characters_in_scene": [c0, c1],
                    "dialogues": d_lines,
                }
            )
        data = {
            "title": clean_premise[:100] or "Çizgi Film Macerası",
            "hook_3s": scenes_sk[0]["dialogues"][0]["text"],
            "characters": default_chars,
            "scenes": scenes_sk,
        }

    # Assign unique voice_key and color to every character
    raw_chars = characters_override or list(data.get("characters") or [])
    cast: list[dict[str, Any]] = []
    voice_by_speaker: dict[str, str] = {}
    for ci, ch in enumerate(raw_chars[:6]):
        if not isinstance(ch, dict):
            continue
        cname = str(ch.get("name") or f"Karakter {ci + 1}").strip()
        vkey = str(ch.get("voice_key") or ordered_pool[ci % len(ordered_pool)]).strip()
        entry = {
            "name": cname,
            "role": str(ch.get("role") or "Karakter").strip(),
            "appearance_en": str(ch.get("appearance_en") or "expressive animated character").strip(),
            "personality_tr": str(ch.get("personality_tr") or "").strip(),
            "default_emotion": str(ch.get("default_emotion") or "dogal_anlatici").strip(),
            "voice_key": vkey,
            "color": str(ch.get("color") or CARTOON_CHAR_COLORS[ci % len(CARTOON_CHAR_COLORS)]),
        }
        cast.append(entry)
        voice_by_speaker[cname.lower()] = vkey

    # Ensure every scene dialogue carries a valid speaker voice_key if unassigned
    norm_scenes: list[dict[str, Any]] = []
    for si, sc in enumerate(data.get("scenes") or []):
        if not isinstance(sc, dict):
            continue
        d_raw = sc.get("dialogues") or []
        d_clean: list[dict[str, Any]] = []
        if isinstance(d_raw, list) and d_raw:
            for dl in d_raw:
                if not isinstance(dl, dict):
                    continue
                spk = str(dl.get("speaker") or (cast[0]["name"] if cast else "Anlatıcı")).strip()
                txt = str(dl.get("text") or "").strip()
                if not txt:
                    continue
                vk = str(dl.get("voice_key") or voice_by_speaker.get(spk.lower()) or ordered_pool[0]).strip()
                d_clean.append(
                    {
                        "speaker": spk,
                        "text": txt,
                        "emotion": str(dl.get("emotion") or "dogal_anlatici").strip(),
                        "voice_key": vk,
                        "pause_after_ms": int(dl.get("pause_after_ms") if dl.get("pause_after_ms") is not None else 180),
                    }
                )
        elif str(sc.get("narration_segment") or "").strip():
            spk = str(sc.get("speaker") or (cast[0]["name"] if cast else "Anlatıcı")).strip()
            vk = voice_by_speaker.get(spk.lower()) or ordered_pool[0]
            d_clean.append(
                {
                    "speaker": spk,
                    "text": str(sc["narration_segment"]).strip(),
                    "emotion": str(sc.get("emotion") or "dogal_anlatici").strip(),
                    "voice_key": vk,
                    "pause_after_ms": 180,
                }
            )
        norm_scenes.append(
            {
                **sc,
                "scene_index": si,
                "dialogues": d_clean,
                "characters_in_scene": sc.get("characters_in_scene") or list(dict.fromkeys(d["speaker"] for d in d_clean)),
                "narration_segment": " ".join(d["text"] for d in d_clean),
            }
        )

    draft = save_script_draft(
        {
            "room_type": "cartoon_studio",
            "sub_genre": preset["id"],
            "title": data.get("title") or clean_premise[:100] or "Çizgi Film Bölümü",
            "hook_3s": data.get("hook_3s") or (norm_scenes[0]["dialogues"][0]["text"] if norm_scenes and norm_scenes[0]["dialogues"] else ""),
            "language": language,
            "target_duration_sec": duration_sec,
            "aspect_ratio": aspect_ratio,
            "recommended_studio": preset["studio"],
            "recommended_style": preset["style"],
            "scenes": norm_scenes,
            "characters": cast,
            "cartoon_meta": {
                "cartoon_style": preset["id"],
                "style_label_tr": preset["label_tr"],
                "age_tone": age_tone,
                "dialogue_count": sum(len(s.get("dialogues") or []) for s in norm_scenes),
            },
            "ai_provider_used": provider_used,
            "status": "ready_for_production",
        }
    )
    return {"draft": draft, "ai_provider_used": provider_used, "warning": warning}
