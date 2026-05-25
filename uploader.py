import os
import re
import random
import time
import threading
from tiktok_uploader.upload import upload_video
from tiktok_uploader import upload as _tt_upload
from tiktok_uploader import auth as _tt_auth
from instagrapi import Client

# Nur ein TikTok-Upload gleichzeitig — verhindert Race Conditions und TikTok-Blocking
_tiktok_upload_lock = threading.Lock()


# ─── Patch 1: page.goto Retry auf ERR_ABORTED + stabileres wait_until ───
# TikTok aborted die Initial-Navigation oft (Redirect-Race). 'domcontentloaded'
# ist deutlich stabiler als 'commit'.
import playwright.sync_api as _pw_sync

_orig_page_goto = _pw_sync.Page.goto
def _patched_goto(self, url, **kwargs):
    # 'commit' aufweichen – fallback auf 'domcontentloaded'
    if kwargs.get('wait_until') == 'commit':
        kwargs['wait_until'] = 'domcontentloaded'
    last_err = None
    for attempt in range(3):
        try:
            return _orig_page_goto(self, url, **kwargs)
        except Exception as e:
            msg = str(e)
            if 'ERR_ABORTED' in msg or 'frame was detached' in msg or 'NS_BINDING_ABORTED' in msg:
                last_err = e
                print(f"[TikTok] goto({url}) abgebrochen (Versuch {attempt+1}/3), retry...")
                time.sleep(random.uniform(1.1, 2.3))
                continue
            raise
    raise last_err if last_err else RuntimeError(f"goto({url}) fehlgeschlagen")

_pw_sync.Page.goto = _patched_goto


def _dismiss_tiktok_popups(page, timeout_ms=8000):
    """
    Wartet aktiv auf das 'Got it'-Popup und klickt es nativ weg.
    Kein blindes time.sleep — nutzt Playwright's wait_for(), das sofort
    returnt wenn das Element erscheint (oder nach timeout_ms aufgibt).
    KEINE JS-Injection, kein MutationObserver, kein window-Flag → keine Bot-Fingerprints.
    """
    try:
        # Accessible-name match auf "Got it" / "I got it" / "Verstanden" (case-insensitive).
        btn = page.get_by_role("button", name=re.compile(
            r"^(i\s+)?(got it|verstanden|ok,?\s*got it)$", re.I
        ))
        # Warte aktiv bis der Button sichtbar wird (max timeout_ms).
        # Kein blindes sleep → reagiert sofort wenn Popup erscheint.
        btn.first.wait_for(state="visible", timeout=timeout_ms)
        # Menschliche Reaktionszeit NACH Erscheinen des Popups.
        time.sleep(random.uniform(0.4, 1.2))
        # locator.click() löst einen echten CDP-Mausevent (isTrusted=true) aus.
        btn.first.click(timeout=2000)
        print("[TikTok] Popup 'Got it' weggeklickt (native).")
    except Exception:
        # Popup nicht erschienen innerhalb timeout → kein Problem, weiter.
        pass


# ─── Monkey-Patches: Popup-Check an mehreren Stellen im Upload-Flow ───
# Das Popup kann sowohl nach Navigation als auch nach Video-Upload erscheinen.

_orig_go_to_upload = _tt_upload._go_to_upload
def _patched_go_to_upload(page):
    _orig_go_to_upload(page)
    _dismiss_tiktok_popups(page, timeout_ms=8000)  # 8s nach Navigation
_tt_upload._go_to_upload = _patched_go_to_upload

_orig_set_video = _tt_upload._set_video
def _patched_set_video(page, *args, **kwargs):
    _orig_set_video(page, *args, **kwargs)
    # Nach Video-Upload: Popup-Check mit kürzerem Timeout (5s),
    # da die Seite hier schon geladen ist.
    _dismiss_tiktok_popups(page, timeout_ms=5000)
_tt_upload._set_video = _patched_set_video


# ─── Patch: _set_interactivity überspringen ───
# TikTok hat die UI für Comment/Stitch/Duet-Checkboxen geändert.
# Die alten XPath-Selektoren finden nichts mehr → 30s Timeout pro Versuch.
# Wir überspringen das komplett – die Defaults (alles an) bleiben erhalten.
def _patched_set_interactivity(page, *args, **kwargs):
    pass  # No-op: TikTok-Defaults sind Comment/Stitch/Duet alle aktiviert
_tt_upload._set_interactivity = _patched_set_interactivity


# ─── Patch: _post_video mit robusteren nativen Klick-Strategien ───
def _patched_post_video(page):
    print("[TikTok] Suche Post-Button...")

    # Selektoren vom spezifisch → generisch
    def _locators():
        return [
            page.locator("//button[@data-e2e='post_video_button']"),
            page.get_by_role("button", name=re.compile(r"^post$", re.I)),
            # Mehrsprachig: Deutsch (Veröffentlichen), Französisch, Spanisch, Russisch
            page.locator("button").filter(has_text=re.compile(
                r"^(Post|Veröffentlichen|Publier|Publicar|Публикация)$", re.I
            )),
            page.locator("//button[contains(@class,'TUXButton--primary')]"),
            page.locator("//button[contains(@class,'submit') or contains(@class,'publish')]"),
        ]

    # Warte max 30s bis ein Button sichtbar ist
    post_btn_found = None
    for _ in range(15):
        for loc in _locators():
            try:
                if loc.first.is_visible(timeout=500):
                    post_btn_found = loc
                    break
            except Exception:
                pass
        if post_btn_found:
            break
        time.sleep(2)

    # Warte zusätzlich max 30s bis data-disabled="false" (falls vorhanden)
    if post_btn_found is not None:
        for _ in range(15):
            try:
                disabled = post_btn_found.first.get_attribute("data-disabled", timeout=1000)
                if disabled != "true":
                    break
            except Exception:
                break
            time.sleep(2)

    # Klick-Versuch mit allen Strategien
    clicked = False
    for i, loc in enumerate(_locators()):
        try:
            loc.first.scroll_into_view_if_needed(timeout=3000)
            time.sleep(random.uniform(0.3, 0.8))
            loc.first.click(timeout=10000)
            print(f"[TikTok] Post-Button geklickt (Strategie {i+1}).")
            clicked = True
            break
        except Exception as e:
            print(f"[TikTok] Post-Button Strategie {i+1} fehlgeschlagen: {str(e)[:80]}")

    # Debug: was ist überhaupt auf der Seite?
    if not clicked:
        try:
            all_btns = page.locator("button").all()
            print(f"[TikTok] DEBUG: {len(all_btns)} Buttons auf der Seite gefunden:")
            for btn in all_btns[:30]:
                try:
                    txt = btn.inner_text(timeout=500).strip().replace('\n', ' ')[:60]
                    vis = btn.is_visible(timeout=200)
                    dis = btn.get_attribute("data-disabled", timeout=200)
                    print(f"  Button: '{txt}' | visible={vis} | data-disabled={dis}")
                except Exception:
                    pass
        except Exception as e:
            print(f"[TikTok] DEBUG Buttons fehlgeschlagen: {e}")

    # Letzter Ausweg: force=True — klickt durch Overlays hindurch (noch isTrusted=true,
    # da CDP-Mausevent; überspringt nur Playwright's Sichtbarkeits-Vorprüfung)
    if not clicked and post_btn_found is not None:
        try:
            time.sleep(random.uniform(0.3, 0.8))
            post_btn_found.first.click(timeout=10000, force=True)
            print("[TikTok] Post-Button geklickt (force=True Fallback).")
            clicked = True
        except Exception as e:
            print(f"[TikTok] force=True Fallback fehlgeschlagen: {str(e)[:80]}")

    if not clicked:
        raise RuntimeError("[TikTok] Post-Button konnte mit keiner Strategie geklickt werden.")

    # "Post now"-Dialog wegklicken falls er erscheint
    try:
        post_now = page.get_by_role("button", name=re.compile(r"post now", re.I))
        if post_now.is_visible(timeout=5000):
            post_now.click()
    except Exception:
        pass

    # Warte auf Upload-Bestätigung (verschiedene Varianten)
    try:
        page.locator(
            "//div[contains(text(), 'Your video has been uploaded')"
            " or contains(text(), 'Video published')"
            " or contains(text(), '视频已发布')]"
        ).wait_for(state="attached", timeout=60000)
        print("[TikTok] Upload-Bestätigung erhalten.")
    except Exception:
        # Bestätigung nicht erkannt, aber Klick war erfolgreich → trotzdem ok
        print("[TikTok] Kein Bestätigungs-Dialog erkannt, Upload gilt als abgeschlossen.")

_tt_upload._post_video = _patched_post_video


def upload_to_tiktok(video_path: str, title: str, schedule=None):
    """
    Lädt ein Video automatisch auf TikTok hoch.
    Bei `schedule` (datetime) nutzt die TikTok-eigene Schedule-Funktion.
    """
    _project_dir = os.path.dirname(os.path.abspath(__file__))
    cookies_path = os.path.join(_project_dir, "cookies.txt")
    if not os.path.exists(cookies_path):
        return {"success": False, "error": "cookies.txt fehlt. Bitte exportiere deine TikTok Cookies (Netscape Format) und speichere sie als cookies.txt im Projektordner."}

    print(f"[TikTok] Warte auf Upload-Lock (nur 1 Upload gleichzeitig)...")
    with _tiktok_upload_lock:
        last_err = None
        for attempt in range(3):
            try:
                if schedule:
                    print(f"[TikTok] Plane Upload (Versuch {attempt+1}/3) für {video_path} um {schedule}...")
                else:
                    print(f"[TikTok] Starte Upload (Versuch {attempt+1}/3) für {video_path}...")

                upload_video(
                    filename=video_path,
                    description=title,
                    cookies=cookies_path,
                    schedule=schedule,
                    headless=False
                )

                msg = "TikTok-Upload erfolgreich geplant!" if schedule else "Erfolgreich auf TikTok hochgeladen!"
                return {"success": True, "message": msg}
            except Exception as e:
                last_err = e
                err_msg = str(e)
                print(f"[TikTok] Fehler (Versuch {attempt+1}/3): {err_msg[:200]}")
                # Bei transient-typischen Fehlern: retry, sonst sofort raus
                if any(x in err_msg for x in ['ERR_ABORTED', 'frame was detached',
                                              'Target page', 'browser has been closed',
                                              'TimeoutError', 'Connection closed']):
                    if attempt < 2:
                        time.sleep(3)
                        continue
                break  # nicht-retrybarer Fehler

        return {"success": False, "error": str(last_err) if last_err else "Unbekannter Fehler"}

def upload_to_instagram(video_path: str, title: str):
    """
    Lädt ein Video als Reel auf Instagram hoch.
    Erfordert INSTAGRAM_USERNAME und INSTAGRAM_PASSWORD in der .env
    """
    from dotenv import load_dotenv
    load_dotenv(override=True)
    
    username = os.getenv("INSTAGRAM_USERNAME")
    password = os.getenv("INSTAGRAM_PASSWORD")
    session_id = os.getenv("INSTAGRAM_SESSION_ID")
    
    if not session_id and (not username or not password):
        return {"success": False, "error": "Instagram Zugangsdaten (oder INSTAGRAM_SESSION_ID) fehlen in der .env Datei!"}
        
    try:
        cl = Client()
        
        if session_id:
            print("[Instagram] Logge ein via Session-ID (umgeht Sicherheitswarnungen)...")
            cl.login_by_sessionid(session_id)
        else:
            print(f"[Instagram] Logge ein als {username}...")
            session_file = "insta_session.json"
            if os.path.exists(session_file):
                cl.load_settings(session_file)
            cl.login(username, password)
            cl.dump_settings(session_file)
        
        print(f"[Instagram] Lade Reel hoch...")
        media = cl.clip_upload(
            video_path,
            caption=title
        )
        return {"success": True, "message": "Erfolgreich als Instagram Reel hochgeladen!"}
    except Exception as e:
        print(f"[Instagram] Fehler: {e}")
        return {"success": False, "error": str(e)}
