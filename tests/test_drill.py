import os
import re
import sys
from datetime import datetime, timedelta

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import conversation  # noqa: E402
import external  # noqa: E402
import flashcards  # noqa: E402
import pattern_modules  # noqa: E402
import grading  # noqa: E402
import progress  # noqa: E402
import spanish_drill as sd  # noqa: E402


def item(target, **kw):
    return {"prompt": "p", "target_form": target, "exercise_type": "t", **kw}


@pytest.mark.parametrize("answer,target,ok,accent_fix", [
    ("hablé", "hablé", True, False),
    ("hable", "hablé", True, True),
    ("HABLÉ ", "hablé", True, False),
    ("hablo", "hablé", False, False),
    ("", "hablé", False, False),
    ("yo hable", "Yo hablé.", True, True),
    ("hablé", "Yo hablé.", True, False),                 # subject pronoun optional
    ("¿Tiene suelto?", "¿Tiene cambio/suelto?", True, False),
    ("tiene cambio", "¿Tiene cambio/suelto?", True, False),  # missing ¿? is fine
    ("Para ser honesta", "Para ser honesto/a.", True, False),
    ("Para ser honesto", "Para ser honesto/a.", True, False),
])
def test_check_answer(answer, target, ok, accent_fix):
    got_ok, _, got_fix = sd.check_answer(answer, item(target))
    assert (got_ok, got_fix) == (ok, accent_fix)


def test_explicit_accepted_forms_win():
    it = item("aquí", accepted_forms=["aquí", "acá"])
    assert sd.check_answer("aca", it)[:2] == (True, "acá")


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("SPANISH_PROGRESS_DB", str(tmp_path / "p.db"))


def test_leitner_flow(db):
    t0 = datetime(2026, 1, 1, 12)
    it = item("fui")
    progress.record_attempt(it, False, module="preterito", now=t0)
    assert [i["target_form"] for i in progress.due_items(now=t0)] == ["fui"]
    progress.record_attempt(it, True, module="preterito", now=t0)         # box 1 -> +1 day
    assert progress.due_items(now=t0 + timedelta(hours=1)) == []
    assert progress.due_count(now=t0 + timedelta(days=1)) == 1
    t1 = t0 + timedelta(days=1)
    progress.record_attempt(it, True, module="preterito", now=t1)         # box 2 -> +7 days
    assert progress.due_count(now=t1 + timedelta(days=6)) == 0
    assert progress.due_count(now=t1 + timedelta(days=7)) == 1
    progress.record_attempt(it, False, module="preterito", now=t1)        # miss resets
    assert progress.due_count(now=t1) == 1


def test_never_missed_cards_not_queued(db):
    progress.record_attempt(item("fui"), True, now=datetime(2026, 1, 1))
    assert progress.due_count(now=datetime(2030, 1, 1)) == 0


def test_breakdown_groups_by_type_then_module():
    a = [{"is_correct": True, "exercise_type": "x", "module": "m"},
         {"is_correct": False, "exercise_type": "x", "module": "m"},
         {"is_correct": True, "exercise_type": "y", "module": "m"}]
    assert dict(progress.breakdown(a)) == {"x": (1, 2), "y": (1, 1)}
    a[2]["module"] = "n"
    assert dict(progress.breakdown(a)) == {"m": (1, 2), "n": (1, 1)}


def test_durations():
    assert sd.drill_duration("mixto") == 600
    assert sd.drill_duration("rutina") == 300
    assert sd.drill_duration("mixto", 180) == 180


def test_every_module_builds_items_that_grade_themselves():
    for module in ["imperativo", "pronombres", "cambios", "pasado", "preterito", "pluscuam", "por_para",
                   "demostrativos", "adverbios", "adjetivos", "numeros", "reflexivos", "participios",
                   "futuro", "estructuras", "lugares", "rutina", "gerundio", "vocabulario",
                   "indefinidos", "preposiciones", "ejercicio", "estar_gerundio", "condicional",
                   "ser_estar", "subjuntivo", "gustar", "se", "relativos", "cond_perfecto",
                   "si_hipotetico", "cognados", "mixto"]:
        items = sd.get_drill_items(module)
        assert items, module
        for it in items:
            assert sd.check_answer(it["target_form"], it)[0], (module, it["target_form"])


def test_ui_drill_logs_and_summarizes(db):
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(os.path.join(os.path.dirname(__file__), "..", "app", "spanish_drill.py"), default_timeout=30)
    item = _start_typed_drill(at, "numeros")
    assert not at.exception
    # Answer wrong and continue; then jump to the end-of-drill screen.
    at.text_input(key=f"answer_{item['id']}").set_value("zzz")
    next(b for b in at.button if "Submit" in b.label).click()
    at.run()
    assert any("Incorrect" in e.value for e in at.error)
    next(b for b in at.button if "Continuar" in b.label).click()
    at.run()
    assert progress.due_count() == 1
    assert len(at.session_state["answers"]) == 1
    # Force the end-of-drill screen.
    at.session_state["current_item_index"] = len(at.session_state["drill_items"])
    at.run()
    assert not at.exception
    assert any("Por tipo" in m.value for m in at.markdown)
    assert any("Repasar lo que fallé" in b.label for b in at.button)
    # Review queue renders in Repaso.
    at.session_state["active_command"] = "!repasar fallos"
    at.run()
    assert not at.exception


def test_imperative_negative_accepts_bare_verb():
    items = sd.get_imperative_drill_items(sd.load_verbs(), count=200)
    neg = next(i for i in items if i["polarity"] == "negative")
    bare = neg["target_form"].split(" ", 1)[1]
    assert sd.check_answer(bare, neg)[0]
    assert sd.check_answer(neg["target_form"], neg)[0]
    # Prompts no longer leak the answer through a half-filled "¡Habla___!" blank.
    assert all("___" not in i["prompt"] for i in items)


def test_make_hint():
    assert sd.make_hint("se lo", 1) == "s_ __"
    assert sd.make_hint("¿Qué tal?", 2) == "¿Qu_ ___?"


def test_reflexive_explanation_strips_suffix_only():
    expl = {i["explanation"] for i in sd.get_reflexivos_drill_items(count=200)}
    assert not any("ntarse" in e for e in expl)


def _app():
    from streamlit.testing.v1 import AppTest
    return AppTest.from_file(os.path.join(os.path.dirname(__file__), "..", "app", "spanish_drill.py"),
                             default_timeout=30)


def test_typed_command_does_not_override_buttons(db):
    at = _app()
    at.run()
    at.sidebar.text_input(key="desktop_typed_cmd").set_value("!drill numeros")
    at.run()
    assert at.session_state["drill_module"] == "numeros"
    next(b for b in at.sidebar.button if b.label.startswith("📜 Pretérito")).click()
    at.run()
    assert at.session_state["active_command"] == "!drill preterito"
    assert at.session_state["drill_module"] == "preterito"
    # Typing a different drill mid-drill really switches drills.
    at.sidebar.text_input(key="desktop_typed_cmd").set_value("!drill futuro")
    at.run()
    assert at.session_state["drill_module"] == "futuro"
    assert not at.exception


def _start_typed_drill(at, module):
    at.session_state["active_command"] = f"!drill {module}"
    at.run()
    # Make sure the first item is a typed one, not multiple choice.
    for it in at.session_state["drill_items"]:
        it.pop("choices", None)
    at.run()
    return at.session_state["drill_items"][0]


def test_accent_button_keeps_typed_text(db):
    at = _app()
    item = _start_typed_drill(at, "numeros")
    at.text_input(key=f"answer_{item['id']}").set_value("ma")
    next(b for b in at.button if b.label == "ñ").click()
    at.run()
    assert at.text_input(key=f"answer_{item['id']}").value == "mañ"
    assert at.session_state["answers"] == []  # an accent tap is not a submission


def test_new_drill_starts_without_last_drills_hint_or_text(db):
    # Question ids restart at 0 in every drill, so a hint or half-typed answer
    # must not carry over to the next drill's first question.
    at = _app()
    _start_typed_drill(at, "numeros")
    next(b for b in at.button if "Pista" in b.label).click()
    at.run()
    at.text_input(key="answer_0").set_value("medio")
    next(b for b in at.sidebar.button if b.label.startswith("📜 Pretérito")).click()
    at.run()
    for it in at.session_state["drill_items"]:
        it.pop("choices", None)
    at.run()
    assert not any("Pista" in i.value for i in at.info)
    assert at.text_input(key="answer_0").value == ""
    assert not at.exception


def test_no_se_reveals_and_queues(db):
    at = _app()
    item = _start_typed_drill(at, "numeros")
    next(b for b in at.button if "No sé" in b.label).click()
    at.run()
    assert any(item["target_form"] in i.value for i in at.info)
    assert at.session_state["answers"][0]["is_correct"] is False
    assert progress.due_count() == 1


def test_hinted_correct_answer_still_queued(db):
    at = _app()
    item = _start_typed_drill(at, "numeros")
    next(b for b in at.button if "Pista" in b.label).click()
    at.run()
    assert any("Pista" in i.value for i in at.info)
    assert item["target_form"] not in " ".join(i.value for i in at.info) or len(item["target_form"]) <= 2
    at.text_input(key=f"answer_{item['id']}").set_value(item["target_form"])
    next(b for b in at.button if "Submit" in b.label).click()
    at.run()
    assert at.session_state["score"] == 1
    assert progress.due_count() == 1


def test_streak_days():
    from datetime import date
    today = date(2026, 3, 10)
    d = lambda n: today - timedelta(days=n)
    assert progress.streak_days([d(0), d(1), d(2), d(4)], today) == 3
    assert progress.streak_days([d(1), d(2)], today) == 2      # not broken before today's practice
    assert progress.streak_days([d(2)], today) == 0


def test_stats_and_progress_page(db):
    now = datetime(2026, 3, 10, 12)
    progress.record_attempt(item("fui"), True, module="preterito", now=now)
    progress.record_attempt(item("cero"), False, module="numeros", now=now - timedelta(days=8))
    s = progress.stats(now=now)
    assert s["total"] == 2 and s["streak"] == 1
    assert s["week"] == (1, 1) and s["prev_week"] == (0, 1)
    assert s["by_module"][0][0] == "numeros"  # weakest first
    at = _app()
    at.session_state["active_command"] = "!progreso"
    at.run()
    assert not at.exception
    assert any(m.label == "Intentos" for m in at.metric)


class _Block:
    def __init__(self, **d):
        self.d = d

    def to_dict(self):
        return dict(self.d)


class _FakeStream:
    def __init__(self, text, stop_reason):
        self.text_stream = iter([text[:5], text[5:]])
        self._final = type("M", (), {"stop_reason": stop_reason, "content": [
            _Block(type="thinking", thinking="", signature="sig"), _Block(type="text", text=text)]})()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def get_final_message(self):
        return self._final


class FakeClient:
    """Records every request; replies with canned text."""
    def __init__(self, reply="¡Hola! ¿Qué tal?", stop_reason="end_turn"):
        self.calls, self.reply, self.stop_reason = [], reply, stop_reason
        self.beta = type("B", (), {"messages": self})()

    def stream(self, **kw):
        # Snapshot the messages: the caller keeps appending to the same list.
        self.calls.append({**kw, "messages": [dict(m) for m in kw["messages"]]})
        return _FakeStream(self.reply, self.stop_reason)


def test_stream_reply_request_shape_and_result():
    client, result = FakeClient(), {}
    text = "".join(conversation.stream_reply(client, "SYS", [{"role": "user", "content": "hola"}], result))
    assert text == "¡Hola! ¿Qué tal?"
    call = client.calls[0]
    assert call["model"] == "claude-opus-5-5" and call["fallbacks"] == "default"
    assert call["betas"] == ["server-side-fallback-2026-07-01"] and call["output_config"] == {"effort": "low"}
    assert [b["type"] for b in result["content"]] == ["thinking", "text"]
    assert conversation.assistant_text(result["content"]) == "¡Hola! ¿Qué tal?"


def test_stream_reply_refusal_raises():
    with pytest.raises(conversation.ChatError):
        list(conversation.stream_reply(FakeClient(stop_reason="refusal"), "S", [{"role": "user", "content": "x"}], {}))


def test_chat_ui_appends_and_replays_history_verbatim(monkeypatch):
    client = FakeClient()
    monkeypatch.setattr(conversation, "credentials_configured", lambda *a: True)
    monkeypatch.setattr(conversation, "get_client", lambda *a: client)
    at = _app()
    at.session_state["active_command"] = "!hablar"
    at.run()
    at.chat_input[0].set_value("Ayer fui al cine.").run()
    assert not at.exception
    at.chat_input[0].set_value("Me gustó mucho.").run()
    first, second = client.calls
    assert first["system"] == second["system"]                # system prompt fixed per conversation
    assert second["messages"][:2] == [first["messages"][0],  # earlier turns replayed unchanged,
                                      {"role": "assistant", "content": [  # thinking block included
                                          {"type": "thinking", "thinking": "", "signature": "sig"},
                                          {"type": "text", "text": "¡Hola! ¿Qué tal?"}]}]
    assert len(at.session_state["chat_hablar"]) == 4


def test_chat_failure_drops_unanswered_turn(monkeypatch):
    monkeypatch.setattr(conversation, "credentials_configured", lambda *a: True)
    monkeypatch.setattr(conversation, "get_client", lambda *a: FakeClient(stop_reason="refusal"))
    at = _app()
    at.session_state["active_command"] = "!rol restaurante"
    at.run()
    at.chat_input[0].set_value("Hola").run()
    assert not at.exception
    assert at.error and at.session_state["chat_rol_" + at.session_state["rol_scenario_restaurante"]] == []


def test_without_credentials_falls_back_to_instructions(monkeypatch):
    monkeypatch.setattr(conversation, "credentials_configured", lambda *a: False)
    at = _app()
    at.session_state["active_command"] = "!hablar"
    at.run()
    assert not at.exception and not at.chat_input
    assert any("Chatear aquí mismo" in e.label for e in at.expander)


def test_missing_credentials_at_request_time_is_a_chat_error(monkeypatch):
    class NoCreds(FakeClient):
        def stream(self, **kw):
            raise TypeError("Could not resolve authentication method. Expected one of api_key, ...")
    with pytest.raises(conversation.ChatError):
        list(conversation.stream_reply(NoCreds(), "S", [{"role": "user", "content": "x"}], {}))


def test_adverb_synonyms_accept_both_answers():
    items = sd.get_adverbios_drill_items(count=999)
    prompts = [i["prompt"] for i in items]
    assert len(prompts) == len(set(prompts))  # one question per English word
    outside = next(i for i in items if i["prompt"].endswith(": outside"))
    assert sd.check_answer("fuera", outside)[0] and sd.check_answer("afuera", outside)[0]


def test_module_names_normalized_and_unknown_rejected(db):
    assert sd.parse_command("!drill Pretérito") == ("drill", "preterito")
    assert all(cmd.split()[1] in sd.KNOWN_MODULES for _, cmd in sd.DRILL_COMMANDS if cmd.startswith("!drill "))
    at = _app()
    at.session_state["active_command"] = "!drill zzz"
    at.run()
    assert not at.exception
    assert any("No existe el módulo" in e.value for e in at.error)
    assert "drill_items" not in at.session_state  # no imperative drill started under the typo


class FakeGrader:
    """Stands in for client.beta.messages.create in grading.judge."""
    def __init__(self, text='{"correct": true, "feedback": "Also natural."}', stop_reason="end_turn", exc=None):
        self.calls, self.text, self.stop_reason, self.exc = [], text, stop_reason, exc
        self.beta = type("B", (), {"messages": self})()

    def create(self, **kw):
        self.calls.append(kw)
        if self.exc:
            raise self.exc
        block = type("T", (), {"type": "text", "text": self.text})()
        return type("R", (), {"stop_reason": self.stop_reason, "content": [block]})()


SENTENCE = {"prompt": "Translate to Spanish (imperfect): I wanted to ask you a favor.", "id": 0,
            "target_form": "Quería pedirte un favor.", "exercise_type": "imperfect", "explanation": "x"}


def test_grading_eligible_only_for_typed_sentences():
    assert grading.eligible(SENTENCE)
    assert grading.eligible(dict(SENTENCE, target_form="Tenía cansancio."))  # short, but a sentence
    assert not grading.eligible(dict(SENTENCE, target_form="quería"))
    assert not grading.eligible(dict(SENTENCE, target_form="se lo"))
    assert not grading.eligible(dict(SENTENCE, choices=["a", "b"]))


def test_judge_request_and_verdicts():
    client = FakeGrader()
    assert grading.judge(client, SENTENCE, "Te quería pedir un favor") == {
        "correct": True, "feedback": "Also natural.", "accent_fix": None}
    kw = client.calls[0]
    assert kw["model"] == "claude-opus-5-5" and kw["fallbacks"] == "default"
    assert kw["output_config"]["effort"] == "low" and kw["output_config"]["format"]["type"] == "json_schema"
    assert "Te quería pedir un favor" in kw["messages"][0]["content"]
    # Every failure means "no verdict", so the drill keeps exact grading.
    assert grading.judge(FakeGrader(stop_reason="refusal"), SENTENCE, "x") is None
    assert grading.judge(FakeGrader(stop_reason="max_tokens"), SENTENCE, "x") is None
    assert grading.judge(FakeGrader(text="not json"), SENTENCE, "x") is None
    assert grading.judge(FakeGrader(exc=TypeError("Could not resolve authentication method")), SENTENCE, "x") is None


def test_word_diff():
    assert grading.word_diff("Yo vivo en Madrid", "Vivía en Madrid.") == "~~Yo vivo~~ **Vivía** en Madrid."
    assert grading.word_diff("vivia en madrid", "Vivía en Madrid.") == "Vivía en Madrid."  # accents/case ignored
    assert grading.word_diff("Vivía en *Madrid", "Vivía en Madrid.") == "Vivía en ~~\\*Madrid~~ **Madrid.**"  # escaped
    assert grading.word_diff("hola", "hola") is None                                      # one-word target
    assert grading.word_diff("", "Vivía en Madrid.") is None
    assert grading.word_diff("Yo quiero pedir un favor", "Mientras estudiaba, oí un ruido extraño.") is None


def _sentence_drill(at, monkeypatch, client):
    monkeypatch.setattr(conversation, "credentials_configured", lambda *a: True)
    monkeypatch.setattr(conversation, "get_client", lambda *a: client)
    at.session_state["active_command"] = "!drill pasado"
    at.run()
    for it in at.session_state["drill_items"]:
        it.pop("choices", None)
    at.run()
    item = at.session_state["drill_items"][0]
    return item


def test_drill_accepts_paraphrase_claude_approves(db, monkeypatch):
    client = FakeGrader()
    at = _app()
    item = _sentence_drill(at, monkeypatch, client)
    at.text_input(key=f"answer_{item['id']}").set_value("una paráfrasis válida")
    next(b for b in at.button if "Submit" in b.label).click()
    at.run()
    assert not at.exception
    assert len(client.calls) == 1 and at.session_state["score"] == 1
    assert any("works too" in m.value for m in at.success)
    assert progress.due_count() == 0  # logged as correct


def test_drill_shows_claude_feedback_and_diff_when_wrong(db, monkeypatch):
    client = FakeGrader(text='{"correct": false, "feedback": "Use the imperfect here."}')
    at = _app()
    item = _sentence_drill(at, monkeypatch, client)
    # One word off: close enough for the word diff to be shown.
    words = item["target_form"].split()
    at.text_input(key=f"answer_{item['id']}").set_value(" ".join(["zzz"] + words[1:]))
    next(b for b in at.button if "Submit" in b.label).click()
    at.run()
    assert at.session_state["score"] == 0 and progress.due_count() == 1
    assert any("Use the imperfect" in i.value for i in at.info)
    assert any(m.value.startswith("🔍") and "~~zzz~~" in m.value for m in at.markdown)


def test_claude_not_asked_when_exact_match_or_single_word(db, monkeypatch):
    client = FakeGrader()
    at = _app()
    item = _sentence_drill(at, monkeypatch, client)
    at.text_input(key=f"answer_{item['id']}").set_value(item["target_form"])
    next(b for b in at.button if "Submit" in b.label).click()
    at.run()
    assert client.calls == [] and at.session_state["score"] == 1


def _find(module, prompt_part, tries=60):
    """The item in `module` whose prompt contains prompt_part (pools are sampled)."""
    for _ in range(tries):
        for it in sd._build_drill_items(module):
            if prompt_part in it["prompt"]:
                return it
    raise AssertionError(f"no {module} item with {prompt_part!r}")


def _ok(answer, item):
    return sd.check_answer(answer, item)[0]


def test_answer_key_corrections():
    assert _find("pasado", "3 o'clock")["target_form"].startswith("Eran las tres")
    assert _find("participios", "'imprimir'")["target_form"] == "impreso"
    assert _find("participios", "'proveer'")["target_form"] == "provisto"
    assert _find("participios", "'maldecir'")["target_form"] == "maldecido"


def test_tu_and_usted_both_accepted_when_english_is_ambiguous():
    hungry = _find("estructuras", "Are you hungry")
    assert _ok("¿Tiene hambre? ¿Tiene sed?", hungry) and _ok("tienes hambre tienes sed", hungry)
    origin = _find("estructuras", "Where are you from")
    assert _ok("¿De dónde eres?", origin) and _ok("¿De dónde es usted?", origin)
    assert _ok("Qué significa tu nombre", _find("estructuras", "[your name]"))  # no literal brackets


def test_common_variants_accepted():
    assert _ok("Voy en tren", _find("rutina", "I go by train"))
    assert _ok("Juego al fútbol", _find("rutina", "I play soccer"))
    assert _ok("Estaba cansada", _find("pasado", "I was tired."))
    assert _ok("en resumen", _find("preposiciones", "in summary"))
    assert _ok("dentro", _find("adverbios", ": inside"))
    assert _ok("adelante", _find("adverbios", ": in front"))


def test_solo_is_not_corrected_to_old_accent():
    only = _find("adverbios", ": only")
    assert sd.check_answer("solo", only) == (True, "solo", False)  # no "Ojo con la tilde" warning


def test_optional_se_verbs_accept_both_forms():
    for infinitive in ("divertir(se)", "acostar(se)"):
        item = _find("cambios", f"'{infinitive}'")
        bare = item["target_form"].removeprefix("me ")
        assert _ok(bare, item) and _ok("me " + bare, item)


def test_pausa_and_resumen_stop_the_clock(db):
    at = _app()
    _start_typed_drill(at, "numeros")
    at.session_state["drill_start_time"] = datetime.now() - timedelta(seconds=60)
    at.session_state["active_command"] = "!pausa"
    at.run()
    assert at.session_state["paused_at"]
    # Ten minutes reading the explanation: the drill ran 60s, then sat paused for 10 min.
    at.session_state["paused_at"] = at.session_state["paused_at"] - timedelta(minutes=10)
    at.session_state["drill_start_time"] = at.session_state["drill_start_time"] - timedelta(minutes=10)
    next(b for b in at.button if "Volver al drill" in b.label).click()
    at.run()
    at.run()
    elapsed = (datetime.now() - at.session_state["drill_start_time"]).total_seconds()
    assert 55 <= elapsed <= 70          # ...don't count against the drill
    assert "paused_at" not in at.session_state
    assert "Drill Complete" not in " ".join(s.value for s in at.success)



def test_estar_gerundio_covers_every_tense_and_the_irregulars():
    import collections, json
    seen = collections.Counter()
    for _ in range(50):
        items = sd.get_estar_gerundio_drill_items()
        assert len(items) == 16
        seen.update(i["exercise_type"] for i in items)
    # Present, future and the four pasts each get ~2 questions per drill.
    for tense in ("presente", "imperfecto", "preterito", "perfecto", "pluscuamperfecto", "futuro"):
        assert seen[f"estar_gerundio_{tense}"] == 100, tense
    assert seen["gerundio_irregular"] == 150 and seen["gerundio_regular"] == 50
    # The lesson's irregular groups are all there.
    d = json.load(open(os.path.join(sd.GRAMMAR_DIR, "estar_gerundio.json")))["estar_gerundio"]
    gerunds = {v["infinitive"]: v["gerund"] for g in d["irregular_groups"] for v in g["verbs"]}
    assert {"dormir": "durmiendo", "poder": "pudiendo", "ir": "yendo", "oír": "oyendo",
            "traer": "trayendo", "reír": "riendo", "vestir": "vistiendo"}.items() <= gerunds.items()


def test_estar_gerundio_skips_verbs_not_used_in_the_progressive():
    for _ in range(100):
        for i in sd.get_estar_gerundio_drill_items():
            if i["prompt"].startswith("Estar + gerundio"):
                assert not any(f"'{v}'" in i["prompt"] for v in ("poder", "preferir", "creer", "ir")), i["prompt"]


def test_estar_gerundio_compound_pasts():
    items = [i for _ in range(30) for i in sd.get_estar_gerundio_drill_items()]
    perfect = next(i for i in items if i["exercise_type"] == "estar_gerundio_perfecto" and i["prompt"].startswith("Estar"))
    assert perfect["target_form"].split()[1] == "estado" and perfect["target_form"].split()[0] in {"he", "has", "ha", "hemos", "han"}
    pluperfect = next(i for i in items if i["exercise_type"] == "estar_gerundio_pluscuamperfecto" and i["prompt"].startswith("Estar"))
    assert pluperfect["target_form"].startswith(("había estado", "habías estado", "habíamos estado", "habían estado"))
    assert sd.check_answer(pluperfect["target_form"].replace("í", "i"), pluperfect)[:3:2] == (True, True)  # accent forgiven, flagged


def test_estar_gerundio_sentence_answers_match_the_tables():
    import json, re
    d = json.load(open(os.path.join(sd.GRAMMAR_DIR, "estar_gerundio.json")))["estar_gerundio"]
    gerund = {v["infinitive"]: v["gerund"] for v in d["regular_verbs"]}
    gerund.update({v["infinitive"]: v["gerund"] for g in d["irregular_groups"] for v in g["verbs"]})
    assert set(d["tense_notes"]) == set(d["estar_forms"]) == set(sd._TENSE_LABELS)
    for x in d["sentences"]:
        estar, ger = x["answer"].rsplit(" ", 1)
        assert estar in d["estar_forms"][x["tense"]].values(), x
        verb = re.search(r"\((\w+)\)", x["sentence"]).group(1)
        if verb in gerund:
            assert ger == gerund[verb], x


def test_estar_gerundio_is_in_menu_review_and_mixto():
    import json
    assert ("🎬 Estar + gerundio", "!drill estar_gerundio") in sd.DRILL_COMMANDS
    concept = sd.get_module_concept("estar_gerundio")
    assert len(concept["uses"]) == 5 + 6  # formation, 3 irregular groups, stative note; one per tense
    assert "estar_gerundio" in sd._MIXTO_MODULES and "progresivo" in sd.KNOWN_MODULES
    sentences = json.load(open(os.path.join(sd.GRAMMAR_DIR, "estar_gerundio.json")))["estar_gerundio"]["sentences"]
    oir = next(x for x in sentences if x["answer"] == "estaba oyendo")
    assert "estaba escuchando" in oir["also_accepted"]



def test_flashcard_deck_building_and_requeue():
    import random as _r
    cards = [{"id": str(i), "deck": "a" if i < 8 else "b"} for i in range(12)]
    deck = flashcards.build_deck(cards, {"a"}, 5, due_keys={"6", "7"}, key_of=lambda c: c["id"], rng=_r.Random(1))
    assert len(deck) == 5 and {c["id"] for c in deck[:2]} == {"6", "7"} and all(c["deck"] == "a" for c in deck)
    assert len(flashcards.build_deck(cards, {"a", "b"}, 0)) == 12
    assert flashcards.requeue(list("abcdef"), 0) == list("bcdaef")
    assert flashcards.requeue(list("ab"), 0) == list("ba")


def test_flashcard_html_is_one_line_and_escaped():
    card = {"spanish": "<b>x</b>", "english": "y", "category": "c", "gender": "", "note": "", "example": "",
            "example_english": "", "is_number": False}
    markup = flashcards.card_html(card, "es_en", "f1")
    assert "\n" not in markup and "<b>x</b>" not in markup and "&lt;b&gt;" in markup


def test_flashcards_flow(db):
    at = _app()
    at.session_state["active_command"] = "!tarjetas"
    at.run()
    next(r for r in at.radio if r.label == "Tarjetas").set_value("10")
    next(b for b in at.button if "Empezar" in b.label).click()
    at.run()
    assert not at.exception and at.session_state["fc"]["total"] == 10
    first = at.session_state["fc"]["queue"][0]
    next(b for b in at.button if "Otra vez" in b.label).click()
    at.run()
    assert at.session_state["fc"]["queue"].index(first) == 3          # comes back 3 cards later
    assert progress.due_count() == 1                                   # and into the review queue
    for _ in range(10):                                                # 10 cards, the missed one included
        next(b for b in at.button if "Lo sabía" in b.label).click()
        at.run()
    assert any("Mazo terminado" in s.value for s in at.success)
    assert any("9 de 10" in s.value for s in at.success)
    assert progress.due_count() == 0                                   # relearned: due tomorrow, not now
    next(b for b in at.button if "Nuevo mazo" in b.label).click()
    at.run()
    assert "fc" not in at.session_state



def _reference():
    import json
    return json.load(open(flashcards.REFERENCE_FILE))


def test_reference_matches_the_document():
    ref = _reference()
    entries = [e for p in ref["parts"] for g in p["groups"] for e in g["entries"]]
    assert len(entries) == ref["_meta"]["total"] == 3563
    sizes = {p["id"]: sum(len(g["entries"]) for g in p["groups"]) for p in ref["parts"]}
    assert sizes == {"expresiones": 640, "verbos": 533, "sustantivos_vida_diaria": 787,
                     "sustantivos_mundo": 858, "adjetivos": 407, "palabras_pequenas": 338}
    assert all(e["spanish"] and e["english"] and e["first_seen"] for e in entries)


def test_flashcards_are_built_from_the_reference():
    cards = flashcards.load_cards()
    # The reference deck only: not the class-notes extras, nor cards read from screenshots.
    ref_cards = [c for c in cards if not c["deck"].startswith(("notas_de_clase", "capturas"))]
    assert len(ref_cards) == 3563 and len({c["id"] for c in cards}) == len(cards)
    decks = flashcards.decks(cards)
    assert len([d for d in decks if d.startswith("expresiones:")]) == 9      # one deck per situation
    assert decks["verbos:todos"] == 533 and decks["adjetivos:todos"] == 407  # verbs, adjectives: one deck each
    assert flashcards.deck_label("expresiones:saludos_y_cortesia") == "💬 Expresiones: saludos y cortesía"
    spanish = {c["spanish"] for c in cards}
    assert {"el", "él", "si", "sí"} <= spanish                                # accent pairs stay separate
    cocina = next(c for c in cards if c["spanish"] == "la cocina")
    assert cocina["gender"] == "f" and cocina["lesson_num"] is not None
    assert not any(c["gender"] for c in cards if c["deck"].startswith(("verbos", "adjetivos", "expresiones")))
    acabar = next(c for c in cards if c["spanish"] == "acabar de")
    assert acabar["lesson"] == "Lección 23" and acabar["example"] == "Acabo de llegar a casa"
    assert "Lección 23" in flashcards.card_html(acabar, "es_en", "x")


def test_class_note_examples_attach_to_reference_cards_and_extras_are_kept():
    cards = flashcards.load_cards()
    gotera = next(c for c in cards if c["spanish"] == "la gotera")
    assert not gotera["deck"].startswith("notas_de_clase")                    # it's a reference card...
    assert gotera["example_from_class"] and gotera["example_english"]         # ...with the whiteboard example
    extras = {c["spanish"] for c in cards if c["deck"] == "notas_de_clase:extra"}
    assert "Vaya recto." in extras and "la gotera" not in extras
    assert sum(1 for c in cards if c["example"]) > 600


def test_flashcard_lesson_helpers():
    assert flashcards.lesson_number("L95") == 95 and flashcards.lesson_number("L112.5") == 112.5
    assert flashcards.lesson_number("Pasado simple") is None
    assert flashcards.lesson_range(flashcards.load_cards()) == (1, 119)
    assert flashcards._key("¿A quién le importa?") == flashcards._key("a quien le importa")
    assert "inclinado" in flashcards._match_keys("inclinado/a")
    assert "la pasa" in flashcards._match_keys("las pasas")


def test_flashcards_by_lesson_range(db):
    at = _app()
    at.session_state["active_command"] = "!tarjetas"
    at.run()
    next(r for r in at.radio if r.label == "Elegir por").set_value("Lección")
    at.run()
    assert at.slider[0].value == (110, 119)                                   # default: last ten lessons
    at.slider[0].set_value((119, 119))
    next(r for r in at.radio if r.label == "Tarjetas").set_value("Todas")
    next(b for b in at.button if "Empezar" in b.label).click()
    at.run()
    cards = {c["id"]: c for c in flashcards.load_cards()}
    queue = at.session_state["fc"]["queue"]
    assert queue and all(cards[cid]["lesson_num"] == 119 for cid in queue)



def test_language_transfer_data():
    data = external.load_lt()
    assert len(data["topics"]) == 27 and [t["track"] for t in data["tracks"]] == list(range(1, 91))
    assert [t["track"] for t in data["tracks"] if not t["topics"]] == [1, 6, 28, 84, 90]
    modules = {m for t in data["topics"] for m in t["app_modules"]}
    assert modules <= sd.KNOWN_MODULES                                    # every mapped drill exists
    for t in data["topics"]:
        if t["status"] != "gap":
            assert t["app_modules"], t["id"]                                  # covered topics are drilled
    # A gap topic can be drilled ahead of the lessons: the subjunctive is.
    assert next(t for t in data["topics"] if t["id"] == "subjuntivo")["app_modules"] == ["subjuntivo"]


def test_language_transfer_tracks_per_module():
    assert external.ranges(external.tracks_for_module("preterito")) == "58–64, 87–89"
    assert external.tracks_for_module("numeros") == []
    assert external.tracks_for_module("condicional") == [41]
    assert external.tracks_for_module("estar_gerundio") == [34, 35]
    assert external.ranges([1, 2, 3, 5, 7, 8]) == "1–3, 5, 7–8"


def test_repaso_shows_language_transfer_tracks(db):
    at = _app()
    at.session_state["active_command"] = "!repasar preterito"
    at.run()
    assert any("Language Transfer" in m.value and "58–64, 87–89" in m.value for m in at.markdown)
    at = _app()
    at.session_state["active_command"] = "!repasar numeros"
    at.run()
    assert not any("Language Transfer" in m.value for m in at.markdown)


def test_language_transfer_ticks_survive_a_restart(db):
    at = _app()
    at.session_state["active_command"] = "!lt"
    at.run()
    assert any("0 / 90" in m.value for m in at.markdown)
    at.checkbox(key="lt_1").check().run()
    at.checkbox(key="lt_2").check().run()
    assert not at.exception
    at = _app()                                                           # a fresh app: nothing in session state
    at.session_state["active_command"] = "!lt"
    at.run()
    assert any("2 / 90" in m.value and "siguiente: **3**" in m.value for m in at.markdown)
    assert at.checkbox(key="lt_1").value and not at.checkbox(key="lt_3").value
    at.checkbox(key="lt_1").uncheck().run()
    assert progress.lt_done() == {2}


def test_condicional_and_ser_estar_drills():
    cond = sd.get_condicional_drill_items()
    assert len(cond) == 15
    tener = [i for _ in range(40) for i in sd.get_condicional_drill_items() if "'tener'" in i["prompt"]]
    assert all(i["target_form"].startswith("tendr") for i in tener) and tener
    types = {i["exercise_type"] for _ in range(20) for i in sd.get_ser_estar_drill_items()}
    assert types == {"ser_estar_ser", "ser_estar_estar", "ser_estar_hay"}
    for module, label in [("condicional", "🤔 Condicional"), ("ser_estar", "⚖️ Ser, estar y hay")]:
        assert (label, f"!drill {module}") in sd.DRILL_COMMANDS and sd.get_module_concept(module)
        assert module in sd._MIXTO_MODULES



def _subj_forms():
    import json
    d = json.load(open(os.path.join(sd.GRAMMAR_DIR, "subjunctive.json")))["subjunctive"]
    return d, {v["infinitive"]: v for g in d["groups"] for v in g["verbs"]}


def test_subjunctive_forms():
    d, verbs = _subj_forms()
    f = lambda inf, person: verbs[inf]["forms"][person]
    assert [f("dar", p) for p in ("yo", "nosotros")] == ["dé", "demos"]
    assert f("dormir", "nosotros") == "durmamos" and f("dormir", "tú") == "duermas"   # -ir: o→u in nosotros
    assert f("sentir", "nosotros") == "sintamos" and f("pensar", "nosotros") == "pensemos"
    assert f("empezar", "yo") == "empiece" and f("empezar", "nosotros") == "empecemos"
    assert f("conocer", "ellos/ustedes") == "conozcan" and f("buscar", "yo") == "busque"
    # Agrees with the subjunctive already in verbs.json for its 12 verbs.
    import json
    core = {v["infinitive"]: v["moods"]["present_subjunctive"]
            for v in json.load(open(os.path.join(sd.DATA_DIR, "verbs", "verbs.json")))["verbs"]}
    for inf, forms in core.items():
        assert verbs[inf]["forms"]["nosotros"] == forms["nosotros"] and verbs[inf]["forms"]["yo"] == forms["yo"]


def test_subjunctive_drill_mix():
    for _ in range(50):
        items = sd.get_subjuntivo_drill_items()
        kinds = [i["exercise_type"] for i in items]
        assert len(items) == 16 and kinds.count("subjuntivo_formas") == 6
        assert kinds.count("indicativo_contraste") == 3                        # knowing WHEN, not just the forms
        for i in items:
            if i["exercise_type"] == "subjuntivo_formas":
                assert "'llover'" not in i["prompt"] and "'gustar'" not in i["prompt"]   # no "yo llueva"


def test_subjunctive_is_wired_in(db):
    assert ("🌱 Subjuntivo presente", "!drill subjuntivo") in sd.DRILL_COMMANDS
    assert "subjuntivo" in sd._MIXTO_MODULES and sd.drill_duration("subjuntivo") == 420
    concept = sd.get_module_concept("subjuntivo")
    assert any(u["name"].startswith("Cuándo: Pero indicativo") for u in concept["uses"])
    assert external.ranges(external.tracks_for_module("subjuntivo")) == "69–71, 74, 76–77, 79, 81–82, 85"
    at = _app()
    at.session_state["active_command"] = "!repasar subjuntivo"
    at.run()
    assert not at.exception
    assert any("69–71, 74, 76–77, 79, 81–82, 85" in m.value for m in at.markdown)


def test_explanations_show_the_completed_sentence():
    assert sd.fill_blank("Cuando yo ___ (tener) tiempo, leo.", "tengo") == "Cuando yo tengo tiempo, leo."
    assert sd.fill_blank("Hoy ___ martes.", "es") == "Hoy es martes."
    for gen in (sd.get_subjuntivo_drill_items, sd.get_estar_gerundio_drill_items, sd.get_ser_estar_drill_items):
        for item in gen():
            assert "___" not in item["explanation"] and not re.search(r"\w \(\w+\) ", item["explanation"].split(" — ")[0])



def _gustar():
    import json
    return json.load(open(os.path.join(sd.GRAMMAR_DIR, "gustar_verbs.json")))["gustar_verbs"]


def test_gustar_data_agrees():
    d = _gustar()
    person = {"mí": "me", "ti": "te", "nosotros": "nos", "ellos": "les", "ellas": "les", "ustedes": "les", "los niños": "les"}
    for x in d["fill_in"]:
        who = re.search(r"\b[Aa] (mí|ti|nosotros|ellos|ellas|ustedes|los niños)\b", x["sentence"])
        assert x["answer"].split()[0] == (person[who.group(1)] if who else "le"), x
    singular_infinitives = next(x for x in d["fill_in"] if "bailar y cantar" in x["sentence"])
    assert singular_infinitives["answer"] == "me gusta"                     # two infinitives, still singular
    assert {v["infinitive"]: v["first_seen"] for v in d["verbs"]}["gustar"] == "L9"


def test_gustar_drill_mix_and_answers():
    for _ in range(30):
        items = sd.get_gustar_drill_items()
        kinds = [i["exercise_type"] for i in items]
        assert (kinds.count("gustar_completar"), kinds.count("gustar_traducir"), kinds.count("gustar_corregir")) == (8, 4, 3)
    d = _gustar()
    item = lambda x: {"target_form": x["spanish"], "also_accepted": x["also_accepted"]}
    coffee = next(x for x in d["translate"] if x["english"] == "I like coffee.")
    assert sd.check_answer("A mí me gusta el café", item(coffee))[0]        # with or without "a mí"
    yo_gusto = next(x for x in d["correct"] if x["english"] == "Yo gusto el café.")
    assert not sd.check_answer("Yo gusto el café.", item(yo_gusto))[0]       # leaving the mistake is wrong


def test_gustar_is_wired_in(db):
    assert ("💛 Gustar y similares", "!drill gustar") in sd.DRILL_COMMANDS
    assert "gustar" in sd._MIXTO_MODULES and sd.drill_duration("gustar") == 420
    concept = sd.get_module_concept("gustar")
    assert any("lección 9" in u["description"] for u in concept["uses"])   # links back to the lessons
    assert external.tracks_for_module("gustar") == [42, 45, 63]
    at = _app()
    at.session_state["active_command"] = "!repasar gustar"
    at.run()
    assert not at.exception and any("42, 45, 63" in m.value for m in at.markdown)


def test_stale_helper_modules_are_reloaded():
    """A redeploy can leave an old copy of a helper module loaded while the new
    script calls functions it doesn't have (AttributeError: module 'progress'
    has no attribute 'due_keys' on Streamlit Cloud)."""
    del progress.due_keys, progress._SOURCE_MTIME          # what a pre-fix, stale copy looks like
    sd._reload_stale_modules(progress)
    assert callable(progress.due_keys)
    progress._SOURCE_MTIME = 0                              # the file changed after it was loaded
    sd._reload_stale_modules(progress)
    assert progress._SOURCE_MTIME == os.path.getmtime(progress.__file__)
    unchanged = progress.due_keys
    sd._reload_stale_modules(progress)                      # nothing changed: no reload
    assert progress.due_keys is unchanged

PATTERN_TRACKS = {"se": [47, 80], "relativos": [83], "cond_perfecto": [43, 55],
                  "si_hipotetico": [78], "cognados": [2, 3, 4, 5, 12],
                  # B1 -> B2 topics the 90 tracks don't reach
                  "subj_imperfecto": [], "estilo_indirecto": [], "conectores": [], "pasiva_ser": []}


@pytest.mark.parametrize("module", list(pattern_modules.MODULES))
def test_pattern_module_data_is_valid(module):
    assert pattern_modules.validate(module) == []


@pytest.mark.parametrize("module", list(pattern_modules.MODULES))
def test_pattern_module_runs_grade_their_own_answers(module):
    import collections
    mix = pattern_modules.MODULES[module]["mix"]
    for _ in range(10):
        items = sd.get_drill_items(module)
        kinds = collections.Counter(i["exercise_type"].split(f"{module}_", 1)[1] for i in items)
        assert dict(kinds) == mix
        for i in items:
            for answer in [i["target_form"]] + i.get("also_accepted", []):
                assert sd.check_answer(answer, i)[0], (module, i["prompt"], answer)
            if i["exercise_type"].endswith("_classify"):
                d = pattern_modules.load(module)
                assert sorted(i["choices"]) == sorted(d["labels"])         # its own labels, not recognition variants


@pytest.mark.parametrize("module", list(pattern_modules.MODULES))
def test_pattern_module_is_wired_in(module, db):
    label = pattern_modules.MODULES[module]["label"]
    assert (label, f"!drill {module}") in sd.DRILL_CATEGORIES["🚀 Adelantado (aún no en clase)"]
    assert module in sd._MIXTO_MODULES and module in sd.KNOWN_MODULES
    assert sd.get_module_concept(module)["uses"]
    assert external.tracks_for_module(module) == PATTERN_TRACKS[module]
    at = _app()
    at.session_state["active_command"] = f"!repasar {module}"
    at.run()
    assert not at.exception
    assert any("Language Transfer" in m.value for m in at.markdown) == bool(PATTERN_TRACKS[module])


def test_review_queue_keeps_alternatives_and_own_choices(db):
    classify = next(i for _ in range(30) for i in pattern_modules.items("se") if i["exercise_type"] == "se_classify")
    translate = next(i for _ in range(30) for i in sd.get_gustar_drill_items()
                     if i["exercise_type"] == "gustar_traducir" and i["also_accepted"])
    random_mc = dict(translate, prompt="mc: " + translate["prompt"], choices=["a", "b", "c", translate["target_form"]])
    for item in (classify, translate, random_mc):
        progress.record_attempt(item, False, module="x")
    review = {i["prompt"]: i for i in progress.due_items()}
    assert sorted(review[classify["prompt"]]["choices"]) == sorted(classify["choices"])   # asked as multiple choice again
    back = review[translate["prompt"]]
    assert all(sd.check_answer(alt, back)[0] for alt in translate["also_accepted"])     # alternatives still count
    assert "choices" not in review[random_mc["prompt"]]                                   # random MC options aren't kept


def test_no_deprecated_use_container_width():
    source = open(os.path.join(os.path.dirname(__file__), "..", "app", "spanish_drill.py")).read()
    assert "use_container_width=True" not in source                       # deprecated; FULL_WIDTH picks per version
    assert sd.FULL_WIDTH in ({"width": "stretch"}, {"use_container_width": True})


def test_backup_round_trip(db, tmp_path, monkeypatch):
    t0 = datetime(2026, 3, 1, 9)
    progress.record_attempt(item("fui"), False, module="preterito", now=t0)
    progress.record_attempt(item("tengo"), True, module="ser_estar", now=t0)
    backup = progress.export_backup(extra={"lt_done": [1, 2]})
    assert backup["app"] == "spanish-learning" and len(backup["attempts"]) == 2 and backup["lt_done"] == [1, 2]
    # A fresh database (what Streamlit Cloud leaves after a redeploy), then restore.
    monkeypatch.setenv("SPANISH_PROGRESS_DB", str(tmp_path / "fresh.db"))
    assert progress.due_count(now=t0) == 0
    assert progress.import_backup(backup) == (2, 2)
    assert progress.due_count(now=t0) == 1
    assert progress.import_backup(backup) == (0, 0)                     # importing twice adds nothing
    with pytest.raises(ValueError):
        progress.import_backup({"something": "else"})


def test_progress_page_offers_backup_even_when_empty(db):
    at = _app()
    at.session_state["active_command"] = "!progreso"
    at.run()
    assert not at.exception
    assert any("Copia de seguridad" in e.label for e in at.expander)


@pytest.mark.parametrize("data", [
    [], {"app": "other"}, {"app": "spanish-learning", "attempts": ["x"]},
    {"app": "spanish-learning", "attempts": [{}]}, {"app": "spanish-learning", "attempts": 5},
    {"app": "spanish-learning", "cards": [{"key": "k"}]},
])
def test_malformed_backup_raises_only_errors_the_page_catches(db, data):
    import sqlite3
    with pytest.raises((ValueError, KeyError, TypeError, AttributeError, sqlite3.Error)):
        progress.import_backup(data)


def test_typed_pausa_and_resumen_keep_the_drill(db):
    at = _app()
    at.run()
    at.sidebar.text_input(key="desktop_typed_cmd").set_value("!drill numeros")
    at.run()
    next(b for b in at.button if "No sé" in b.label).click()
    at.run()
    for cmd in ("!resumen", "!pausa"):
        at.sidebar.text_input(key="desktop_typed_cmd").set_value(cmd)
        at.run()
        assert at.session_state["drill_active"]
        assert len(at.session_state["answers"]) == 1
    assert not at.exception


def test_changing_duration_mid_drill_keeps_its_length(db):
    at = _app()
    at.run()
    at.sidebar.text_input(key="desktop_typed_cmd").set_value("!drill preterito")
    at.run()
    started_with = at.session_state["drill_duration_s"]
    at.session_state["drill_start_time"] -= timedelta(minutes=4)
    at.sidebar.selectbox(key="duration_choice").set_value("3 min")
    at.run()
    assert at.session_state["drill_duration_s"] == started_with
    assert at.session_state["drill_active"]
    assert not any("Complete" in t.value for t in at.success)
    assert not at.exception


def test_blank_submit_is_not_counted(db):
    at = _app()
    item = _start_typed_drill(at, "numeros")
    next(b for b in at.button if "Submit" in b.label).click()
    at.run()
    assert at.session_state["answers"] == []
    assert any("No sé" in w.value for w in at.warning)
    assert at.text_input(key=f"answer_{item['id']}") is not None  # still on the question
    assert progress.due_count() == 0


def test_blank_multiple_choice_submit_is_not_counted(db):
    at = _app()
    at.session_state["active_command"] = "!drill numeros"
    at.run()
    for it in at.session_state["drill_items"]:
        it["choices"] = [it["target_form"], "otra"]
    at.run()
    next(b for b in at.button if "Submit" in b.label).click()
    at.run()
    assert at.session_state["answers"] == []
    assert not at.exception


def test_backup_with_unreadable_date_is_refused_and_stats_survive_bad_rows(db):
    bad = {"app": "spanish-learning", "attempts": [{"ts": "garbage", "target_form": "x", "is_correct": 1}]}
    with pytest.raises(ValueError):
        progress.import_backup(bad)
    assert progress.stats()["total"] == 0  # nothing was stored
    # A bad row already in the log is skipped, not a crash.
    import sqlite3
    with sqlite3.connect(progress.db_path()) as conn:
        conn.execute("INSERT INTO attempts (ts, target_form, is_correct) VALUES ('garbage', 'x', 1)")
    assert progress.stats() is not None


def test_flashcard_review_item_accepts_other_cards_for_same_prompt():
    cards = [
        {"id": "a", "category": "frases", "english": "me too", "spanish": "yo también", "deck": "d"},
        {"id": "b", "category": "frases", "english": "me too", "spanish": "a mí también", "deck": "d"},
    ]
    same = flashcards.same_meaning(cards, sd.split_alternates)
    item = flashcards.quiz_item(cards[0], sd.split_alternates, same)
    assert item["target_form"] == "yo también"
    assert sd.check_answer("a mí también", item)[0]
    # The review card's identity doesn't change.
    assert progress.card_key(item) == progress.card_key(flashcards.quiz_item(cards[0], sd.split_alternates))


def test_unexpected_api_error_becomes_chat_error():
    anthropic = pytest.importorskip("anthropic")

    class Client:
        class beta:
            class messages:
                @staticmethod
                def stream(**kw):
                    raise anthropic.APIError("boom", None, body=None)

    with pytest.raises(conversation.ChatError):
        list(conversation.stream_reply(Client, "s", [{"role": "user", "content": "hola"}], {}))


def test_redo_missed_flashcards_keeps_mixed_direction(db):
    at = _app()
    at.session_state["active_command"] = "!tarjetas"
    at.run()
    cid = next(iter(flashcards.load_cards()))["id"]
    at.session_state["fc"] = {"direction": "mix", "queue": [], "dirs": {cid: "es_en"}, "missed": [cid],
                              "done": 1, "total": 1, "flips": 0}
    at.run()
    next(b for b in at.button if "Otra vez las falladas" in b.label).click()
    at.run()
    assert at.session_state["fc"]["direction"] == "mix"
    assert not at.exception


def test_answering_again_refreshes_the_stored_review_item(db):
    old = {"prompt": "p", "target_form": "yo también"}
    progress.record_attempt(old, False)
    progress.record_attempt(dict(old, accepted_forms=["yo también", "a mí también"]), False)
    assert progress.due_items()[0]["accepted_forms"] == ["yo también", "a mí también"]


def test_backup_with_rows_that_are_not_records_gets_a_readable_error(db):
    with pytest.raises(ValueError, match="fecha"):
        progress.import_backup({"app": "spanish-learning", "attempts": ["x"]})


def test_missing_accent_counts_as_a_miss_and_shows_the_spelling(db):
    at = _app()
    _start_typed_drill(at, "preterito")
    items = at.session_state["drill_items"]
    item = dict(items[0], target_form="habló", accepted_forms=["habló"], also_accepted=[])
    items[0] = item
    at.run()
    plain = "hablo"
    at.text_input(key=f"answer_{item['id']}").set_value(plain)
    next(b for b in at.button if "Submit" in b.label).click()
    at.run()
    assert at.session_state["answers"][0]["is_correct"] is False
    assert any("only the accent is missing" in w.value and "habló" in w.value for w in at.warning)
    assert not at.error and not at.success                                          # yellow, not red or green
    assert progress.due_count() == 1


def _answer_first_item(item_changes, typed):
    at = _app()
    _start_typed_drill(at, "preterito")
    items = at.session_state["drill_items"]
    items[0] = dict(items[0], **item_changes)
    at.run()
    at.text_input(key=f"answer_{items[0]['id']}").set_value(typed)
    next(b for b in at.button if "Submit" in b.label).click()
    at.run()
    return at


def test_feedback_colours_green_yellow_red(db):
    target = {"target_form": "habló", "accepted_forms": ["habló"], "also_accepted": []}
    green = _answer_first_item(target, "habló")
    assert green.success and not green.warning and not green.error
    yellow = _answer_first_item(target, "hablo")
    assert yellow.warning and not yellow.success and not yellow.error
    red = _answer_first_item(target, "hablé")
    assert red.error and not red.success and not any("accent" in w.value for w in red.warning)


def test_resumen_before_any_answer_keeps_the_way_back(db):
    at = _app()
    at.session_state["active_command"] = "!drill numeros"
    at.run()
    next(b for b in at.button if "Resumen" in b.label).click()
    at.run()
    next(b for b in at.button if "Volver al drill" in b.label).click()
    at.run()
    assert at.session_state["drill_module"] == "numeros" and at.session_state["drill_active"]
    assert at.session_state["active_command"] == "!drill numeros"
    assert not at.exception


def test_leaving_a_drill_midway_can_be_picked_up_again(db):
    at = _app()
    at.run()
    at.sidebar.text_input(key="desktop_typed_cmd").set_value("!drill numeros")
    at.run()
    items = at.session_state["drill_items"]
    next(b for b in at.button if "No sé" in b.label).click()
    at.run()
    next(b for b in at.button if "Continuar" in b.label).click()
    at.run()
    started = at.session_state["drill_start_time"]
    # A stray tap on another screen...
    next(b for b in at.sidebar.button if "progreso" in b.label.lower()).click()
    at.run()
    assert not at.session_state["drill_active"]
    resume = next(b for b in at.sidebar.button if b.label.startswith("▶️ Seguir"))
    resume.click()
    at.run()
    # ...doesn't lose the drill: same questions, same place, same score.
    assert at.session_state["drill_active"] and at.session_state["drill_module"] == "numeros"
    assert at.session_state["drill_items"] == items
    assert at.session_state["current_item_index"] == 1 and len(at.session_state["answers"]) == 1
    assert at.session_state["drill_start_time"] >= started  # time away doesn't count
    assert not any(b.label.startswith("▶️ Seguir") for b in at.sidebar.button)
    assert not at.exception


def test_nothing_to_pick_up_after_leaving_an_untouched_drill(db):
    at = _app()
    at.run()
    at.sidebar.text_input(key="desktop_typed_cmd").set_value("!drill numeros")
    at.run()
    next(b for b in at.sidebar.button if b.label == "🏠 Home").click()
    at.run()
    assert not any(b.label.startswith("▶️ Seguir") for b in at.sidebar.button)


# --- hosted progress store, schema migration, concepts, ingestion contracts ------

@pytest.fixture
def turso(monkeypatch, tmp_path):
    """progress.py pointed at a fake Turso server instead of a local file."""
    from fake_turso import FakeTurso
    server = FakeTurso()
    monkeypatch.setenv("SPANISH_PROGRESS_DB", str(tmp_path / "must_stay_unused.db"))
    monkeypatch.setenv("TURSO_DATABASE_URL", server.url)
    monkeypatch.setenv("TURSO_AUTH_TOKEN", server.token)
    monkeypatch.setattr(progress, "RETRY_AFTER_SECONDS", 0)   # tests recover at once
    monkeypatch.setattr(progress, "_paused_until", None)
    monkeypatch.setattr(progress, "_unsent", [])                # nothing queued by an earlier test
    progress._hosted.clear()
    yield server
    progress._hosted.clear()
    server.close()


def test_hosted_store_runs_the_same_progress_logic(turso, tmp_path):
    t0 = datetime(2026, 1, 1, 12)
    assert progress.is_hosted()
    assert progress.record_attempt(item("fui"), False, module="preterito", now=t0, typed_answer="fue")
    assert progress.record_attempt(item("habló"), False, module="preterito", now=t0, typed_answer="hablo",
                                   error_tag="accent")
    assert progress.record_attempt(item("tengo"), True, module="rutina", now=t0)
    assert progress.due_count(now=t0) == 2 and progress.storage_problem() is None
    assert {i["target_form"] for i in progress.due_items(now=t0)} == {"fui", "habló"}
    assert progress.due_keys(now=t0) == {progress.card_key(item("fui")), progress.card_key(item("habló"))}
    assert progress.stats(now=t0)["total"] == 3
    # Leitner: right today -> tomorrow; right again -> a week later.
    progress.record_attempt(item("fui"), True, now=t0)
    assert progress.due_count(now=t0) == 1 and progress.due_count(now=t0 + timedelta(days=1)) == 2
    assert progress.set_lt_done(4) and progress.set_lt_done(9) and progress.set_lt_done(4, False)
    assert progress.lt_done() == {9}
    backup = progress.export_backup()
    assert backup["version"] == 2 and backup["lt_done"] == [9] and len(backup["attempts"]) == 4
    assert [a["error_tag"] for a in backup["attempts"]] == [None, "accent", None, None]
    assert backup["attempts"][0]["typed_answer"] == "fue"
    assert backup["attempts"][0]["card_key"] == progress.card_key(item("fui"))
    assert not (tmp_path / "must_stay_unused.db").exists()  # nothing was written locally


def test_hosted_batch_is_all_or_nothing(turso):
    hosted = progress._store()
    with pytest.raises(progress.StoreError):
        hosted.batch([("INSERT INTO lt_done (track) VALUES (?)", (1,)),
                      ("INSERT INTO no_such_table VALUES (1)", ())])
    assert progress.lt_done() == set()
    assert hosted.batch([("INSERT INTO lt_done (track) VALUES (?)", (1,)),
                         ("INSERT INTO lt_done (track) VALUES (?)", (2,))]) == [1, 1]
    assert progress.lt_done() == {1, 2}


def test_hosted_store_failures_never_raise_and_are_reported(turso, monkeypatch):
    progress.record_attempt(item("fui"), False)
    turso.fail_next = 5
    assert progress.record_attempt(item("fui"), False) is False
    assert progress.storage_problem()
    assert progress.due_count() == 0 and progress.due_items() == [] and progress.stats() is None
    turso.fail_next = 0
    assert progress.due_count() == 1 and progress.storage_problem() is None
    # A wrong token is a failure too, not a crash.
    monkeypatch.setenv("TURSO_AUTH_TOKEN", "wrong")
    assert progress.record_attempt(item("fui"), False) is False and "401" in progress.storage_problem()


def test_hosted_store_is_left_alone_for_a_while_after_a_failure(turso, monkeypatch):
    monkeypatch.setattr(progress, "RETRY_AFTER_SECONDS", 30)
    progress.due_count()
    turso.fail_next = 1
    assert progress.record_attempt(item("fui"), False) is False
    before = turso.requests
    assert progress.record_attempt(item("fui"), False) is False and progress.due_count() == 0
    assert turso.requests == before           # no waiting on a database that is down
    assert progress.storage_problem()
    monkeypatch.setattr(progress, "_paused_until", datetime.now() - timedelta(seconds=1))
    assert progress.record_attempt(item("fui"), False) and progress.storage_problem() is None


def test_hosted_store_retries_a_dropped_connection(turso):
    hosted = progress._store()
    hosted._conn.close()                      # what a stale keep-alive connection looks like...
    hosted._conn.sock = None
    assert progress.set_lt_done(7) and progress.lt_done() == {7}
    turso.fail_next = 0
    before = turso.requests
    progress.due_count()
    assert turso.requests == before + 1       # ...and normally one answer is one request


def test_recording_an_answer_is_one_request_when_hosted(turso):
    progress.record_attempt(item("fui"), False)   # includes the one-off schema check
    before = turso.requests
    progress.record_attempt(item("fui"), True)
    assert turso.requests == before + 1


def test_old_database_gains_the_new_columns_and_keeps_its_rows(db, tmp_path):
    import sqlite3
    with sqlite3.connect(progress.db_path()) as conn:          # the schema before this change
        conn.executescript("""
            CREATE TABLE attempts (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, module TEXT,
                                   exercise_type TEXT, target_form TEXT NOT NULL, is_correct INTEGER NOT NULL);
            CREATE TABLE cards (key TEXT PRIMARY KEY, item_json TEXT NOT NULL, box INTEGER NOT NULL, due TEXT NOT NULL,
                                attempts INTEGER NOT NULL DEFAULT 0, misses INTEGER NOT NULL DEFAULT 0);
            INSERT INTO attempts (ts, module, target_form, is_correct) VALUES ('2026-01-01T10:00:00', 'preterito', 'fui', 0);
            INSERT INTO cards VALUES ('k', '{"prompt": "p", "target_form": "fui"}', 0, '2026-01-01T10:00:00', 1, 1);
        """)
    (tmp_path / "lt_progress.json").write_text('{"done": [3, 5]}')  # the old listening file, next to it
    assert progress.due_count() == 1
    assert progress.lt_done() == {3, 5}
    assert progress.record_attempt(item("vi"), False, typed_answer="ví", error_tag="accent")
    rows = progress.export_backup()["attempts"]
    assert [(r["target_form"], r["typed_answer"], r["error_tag"]) for r in rows] == [("fui", None, None),
                                                                                    ("vi", "ví", "accent")]
    (tmp_path / "lt_progress.json").write_text('{"done": [3, 5, 80]}')
    assert progress.lt_done() == {3, 5}                         # the old file is read once, not on every start


def test_version_1_backup_moves_into_the_hosted_store(turso):
    v1 = {"app": "spanish-learning", "version": 1, "lt_done": [1, 2],
          "attempts": [{"ts": "2026-03-01T09:00:00", "module": "preterito", "exercise_type": "t",
                        "target_form": "fui", "is_correct": 0}],
          "cards": [{"key": "k", "item_json": '{"prompt": "p", "target_form": "fui"}', "box": 0,
                     "due": "2026-03-01T09:00:00", "attempts": 1, "misses": 1}]}
    assert progress.import_backup(v1) == (1, 1)
    assert progress.import_backup(v1) == (0, 0)
    assert progress.due_count(now=datetime(2026, 3, 2)) == 1 and progress.lt_done() == {1, 2}


def test_migration_script(turso, tmp_path, capsys):
    import importlib.util
    import json as _json
    backup = tmp_path / "b.json"
    backup.write_text(_json.dumps({"app": "spanish-learning", "version": 1, "lt_done": [4], "cards": [],
                                   "attempts": [{"ts": "2026-03-01T09:00:00", "target_form": "fui", "is_correct": 1}]}))
    spec = importlib.util.spec_from_file_location(
        "migrate_progress", os.path.join(os.path.dirname(__file__), "..", "scripts", "migrate_progress.py"))
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    assert script.main(["x", str(backup)]) == 0
    out = capsys.readouterr().out
    assert "Turso" in out and "Added 1 attempts" in out and "1 listening ticks" in out
    (tmp_path / "bad.json").write_text("{}")
    assert script.main(["x", str(tmp_path / "bad.json")]) == 1
    assert script.main(["x", "--check"]) == 0 and "Check passed" in capsys.readouterr().out
    assert progress._store().query("SELECT * FROM meta WHERE key='check'") == []
    turso.token = "changed"                                      # e.g. an expired or mistyped token
    assert script.main(["x", "--check"]) == 1 and "CHECK FAILED" in capsys.readouterr().out


def test_app_on_hosted_store_logs_answers_and_hides_restore(turso):
    at = _app()
    item_ = _start_typed_drill(at, "numeros")
    at.text_input(key=f"answer_{item_['id']}").set_value("xyz")
    next(b for b in at.button if "Submit" in b.label).click()
    at.run()
    assert not at.exception
    logged = progress.export_backup()["attempts"]
    assert [(a["typed_answer"], a["is_correct"], a["card_key"]) for a in logged] == [
        ("xyz", 0, progress.card_key(item_))]
    assert any("1 para repasar" in c.value for c in at.sidebar.caption)   # the cached count was refreshed
    at.session_state["active_command"] = "!progreso"
    at.run()
    assert not at.exception
    assert any("Copia de seguridad" in e.label for e in at.expander)
    next(b for b in at.button if "Preparar copia" in b.label).click()
    at.run()
    assert at.session_state["backup_ready"] and not at.exception


def test_app_warns_when_progress_is_not_being_saved(turso):
    at = _app()
    at.run()
    assert not any("No se está guardando" in w.value for w in at.sidebar.warning)
    turso.fail_next = 50
    at.session_state["active_command"] = "!drill numeros"
    at.run()
    next(b for b in at.button if "No sé" in b.label).click()
    at.run()
    at.run()
    assert not at.exception                                      # the drill carries on
    assert any("No se está guardando" in w.value for w in at.sidebar.warning)


def test_concepts_cover_every_drill():
    import concepts
    assert concepts.validate() == []
    assert "accent" in concepts.error_tags()                     # the one tag the app sets itself
    modules = {cmd.split()[1] for _, cmd in sd.DRILL_COMMANDS if cmd.startswith("!drill ")} | set(sd._MIXTO_MODULES)
    for module in sorted(modules - {"mixto", "fallos"}):
        by_module = concepts.concept_for(module=module)
        assert by_module, f"module {module!r} has no concept"
        for it in sd._build_drill_items(module):
            assert concepts.concept_for(exercise_type=it["exercise_type"]) == by_module, (module, it["exercise_type"])
            assert concepts.concept_for(it.get("module"), it["exercise_type"]) == by_module
    cards = flashcards.load_cards()
    kinds = {concepts.concept_for("tarjetas", flashcards.quiz_item(c, sd.split_alternates)["exercise_type"])
             for c in cards}
    assert kinds == {"vocab_de_clase", "expresiones"}
    assert concepts.concept_for("nope", "nope") is None


def test_concepts_validation_catches_mistakes(tmp_path):
    import concepts
    import json as _json
    bad = tmp_path / "c.json"
    bad.write_text(_json.dumps({"concepts": [
        {"id": "a", "label": "A", "kind": "grammar", "modules": ["m"]},
        {"id": "a", "label": "", "kind": "nope", "modules": ["m"], "parent": "zzz"}]}))
    problems = " ".join(concepts.validate(str(bad)))
    assert all(word in problems for word in ("duplicate id", "kind must be", "empty label", "module 'm'", "parent"))


def _schemas():
    pytest.importorskip("pydantic")
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
    from ingest import schemas
    return schemas


def _artifact(S):
    return S.Artifact(sha256="ab" * 32, filename="IMG_1.png", kind="whiteboard", lesson="L119",
                      ingested_at=datetime(2026, 11, 11, 10), extractor={"model": "m", "prompt_version": "v1"})


def test_observation_file_round_trip():
    S = _schemas()
    extraction = S.Extraction(kind="whiteboard", lesson="L119", observations=[
        {"type": "vocab", "region": "board", "verbatim": "el valde", "spanish": "el balde", "english": "bucket",
         "concept_ids": ["vocab_de_clase"], "confidence": "high"},
        {"type": "correction", "region": "tutor_annotation", "verbatim": "yo hablo ayer -> hablé",
         "spanish": "Yo hablé ayer.", "correction": {"wrong": "yo hablo ayer", "right": "yo hablé ayer",
                                                     "why": "pasado: pretérito"},
         "concept_ids": ["preterito"], "error_tags": ["tense_choice"], "confidence": "medium"}])
    staged = S.stage(_artifact(S), extraction)
    assert [o.id for o in staged.observations] == ["abababababab-1", "abababababab-2"]
    assert all(o.status == "pending" for o in staged.observations) and staged.filename == "abababababab.json"
    again = S.ObservationFile.model_validate_json(staged.model_dump_json())
    assert again == staged
    # The reply format given to Claude must stay free of constraints it can't enforce.
    import json as _json
    text = _json.dumps(S.Extraction.model_json_schema())
    assert not any(f'"{key}":' in text for key in ("pattern", "minimum", "maximum", "minLength", "maxLength", "format"))


@pytest.mark.parametrize("change,message", [
    ({"concept_ids": ["no_such_concept"]}, "not grammar/vocab concepts"),
    ({"concept_ids": ["accent"]}, "not grammar/vocab concepts"),        # an error tag is not a topic
    ({"type": "correction"}, "needs its wrong/right pair"),
    ({"error_tags": ["accent"]}, "only a 'correction'"),
    ({"type": "correction", "correction": {"wrong": "a", "right": "a"}}, "are the same"),
    ({"type": "correction", "correction": {"wrong": "a", "right": "b"}, "error_tags": ["preterito"]}, "not error tags"),
    ({"spanish": "  "}, "must not be blank"),
    ({"region": "ui_noise"}, "region"),
    ({"surprise": 1}, "surprise"),
])
def test_observation_rules(change, message):
    S = _schemas()
    base = {"type": "vocab", "region": "board", "verbatim": "x", "spanish": "x", "confidence": "high"}
    with pytest.raises(ValueError, match=message):
        S.ExtractedObservation(**{**base, **change})


def test_stored_observation_and_artifact_rules():
    S = _schemas()
    art = _artifact(S)
    base = {"type": "vocab", "region": "board", "verbatim": "x", "spanish": "x", "confidence": "high",
            "artifact_id": art.sha256}
    with pytest.raises(ValueError, match="id must start"):
        S.Observation(**base, id="zzz-1")
    with pytest.raises(ValueError, match="duplicate_of"):
        S.Observation(**base, id="abababababab-1", status="duplicate")
    with pytest.raises(ValueError, match="sha256"):
        S.Artifact(**{**art.model_dump(), "sha256": "ABC"})
    with pytest.raises(ValueError, match="lesson"):
        S.Artifact(**{**art.model_dump(), "lesson": "lesson 3"})
    one = S.Observation(**base, id="abababababab-1")
    with pytest.raises(ValueError, match="unique"):
        S.ObservationFile(artifact=art, observations=[one, one])


def test_answers_given_while_the_hosted_store_is_down_are_sent_later(turso, monkeypatch):
    monkeypatch.setattr(progress, "RETRY_AFTER_SECONDS", 30)
    monkeypatch.setattr(progress, "_unsent", [])
    t0 = datetime(2026, 1, 1, 12)
    progress.record_attempt(item("uno"), False, now=t0)
    turso.fail_next = 1
    assert progress.record_attempt(item("dos"), False, now=t0) is False          # the failure itself
    assert progress.record_attempt(item("tres"), True, now=t0) is False          # during the pause: no request
    assert progress.set_lt_done(5) is False
    assert progress.unsent_count() == 3 and progress.storage_problem()
    monkeypatch.setattr(progress, "_paused_until", None)                         # the pause is over
    assert progress.due_count(now=t0) == 2                                       # sent first, so already counted
    assert progress.unsent_count() == 0 and progress.storage_problem() is None
    assert [a["target_form"] for a in progress.export_backup()["attempts"]] == ["uno", "dos", "tres"]
    assert progress.lt_done() == {5}
    # A local file has no queue: a failed write there is simply reported.
    monkeypatch.delenv("TURSO_DATABASE_URL")
    monkeypatch.setenv("SPANISH_PROGRESS_DB", "/proc/nope/p.db")
    assert progress.record_attempt(item("x"), False) is False and progress.unsent_count() == 0


def test_subject_pronoun_is_accepted_when_the_question_names_it():
    asks_nosotros = item("escribimos", prompt="Conjugate 'escribir' (to write) in preterite, nosotros form.")
    assert sd.check_answer("nosotros escribimos", asks_nosotros) == (True, "escribimos", False)
    assert sd.check_answer("Nosotros  escribimos.", asks_nosotros)[0]
    assert not sd.check_answer("yo escribimos", asks_nosotros)[0]          # not the person asked for
    assert not sd.check_answer("nosotros escribieron", asks_nosotros)[0]   # the verb still has to be right
    assert not sd.check_answer("nosotros", asks_nosotros)[0]
    asks_el = item("habló", prompt="Pretérito de 'hablar' — él/ella/usted")
    assert sd.check_answer("él habló", asks_el) == (True, "habló", False)
    assert sd.check_answer("el habló", asks_el)[0]                         # the pronoun's accent isn't the point
    assert sd.check_answer("ella hablo", asks_el) == (True, "habló", True)  # but the verb's is (scored as a miss)
    assert sd.check_answer("usted habló", asks_el)[0] and not sd.check_answer("ustedes habló", asks_el)[0]
    in_blank = item("estuve", prompt="La semana pasada (estar/yo) _____ de baja.")
    assert sd.check_answer("yo estuve", in_blank)[0]
    no_person = item("el libro", prompt="Translate: the book")
    assert not sd.check_answer("yo el libro", no_person)[0]
    article = item("come", prompt="Completa: el perro ___ (comer)")        # "el" the article is not "él"
    assert not sd.check_answer("él come", article)[0]



# --- the Claude judge and the exact match agree about accents and pronouns --------------

def test_judge_reports_accent_only_fixes_and_distrusts_rewrites():
    reply = '{"correct": true, "corrected": "%s", "feedback": ""}'
    fixed = grading.judge(FakeGrader(reply % "Te quería pedir un favor."), SENTENCE, "te queria pedir un favor")
    assert fixed == {"correct": True, "feedback": "", "accent_fix": "Te quería pedir un favor."}
    # Accents right: nothing to fix. Capitals and punctuation are not accents.
    assert grading.judge(FakeGrader(reply % "Te quería pedir un favor"), SENTENCE, "te quería pedir un favor.")["accent_fix"] is None
    # A "correction" that changes words says nothing about accents, so it is ignored.
    assert grading.judge(FakeGrader(reply % "Quería pedirte un favor."), SENTENCE, "te queria pedir un favor")["accent_fix"] is None
    assert grading.judge(FakeGrader('{"correct": true, "feedback": ""}'), SENTENCE, "x")["accent_fix"] is None  # old-style reply
    assert "accents" in grading._SYSTEM and "corrected" in grading._SCHEMA["required"]


def test_reworded_answer_without_accents_is_the_same_yellow_miss_as_an_exact_one(db, monkeypatch):
    # Exact path: right answer, accent missing -> yellow, a miss.
    exact = _app()
    item = _sentence_drill(exact, monkeypatch, FakeGrader())
    items = exact.session_state["drill_items"]
    items[0] = {k: v for k, v in dict(item, target_form="Quería pedirte un favor.").items() if k != "accepted_forms"}
    exact.run()                                                                  # (a target that has accents)
    exact.text_input(key=f"answer_{item['id']}").set_value("queria pedirte un favor")
    next(b for b in exact.button if "Submit" in b.label).click()
    exact.run()
    assert exact.warning and not exact.success and not exact.error and exact.session_state["score"] == 0
    # Judged path: reworded, accents missing. The judge says right Spanish and gives the accented version.
    client = FakeGrader('{"correct": true, "corrected": "Me encontraba mal, pero tenía que ir.", "feedback": "Natural."}')
    judged = _app()
    item = _sentence_drill(judged, monkeypatch, client)
    judged.text_input(key=f"answer_{item['id']}").set_value("Me encontraba mal, pero tenia que ir.")
    next(b for b in judged.button if "Submit" in b.label).click()
    judged.run()
    assert not judged.exception and len(client.calls) == 1
    assert any("only the accent is missing" in w.value and "Me encontraba mal, pero tenía que ir." in w.value
               for w in judged.warning)
    assert not judged.success and not judged.error and judged.session_state["score"] == 0
    assert judged.session_state["answers"][0]["is_correct"] is False
    assert progress.due_count() >= 1
    attempt = progress.export_backup()["attempts"][-1]                           # (the exact-path miss is the one before)
    assert attempt["error_tag"] == "accent" and attempt["is_correct"] == 0
    # Same reworded answer with its accents right: judged correct, green, not a miss.
    client = FakeGrader('{"correct": true, "corrected": "Me encontraba mal, pero tenía que ir.", "feedback": ""}')
    judged = _app()
    item = _sentence_drill(judged, monkeypatch, client)
    judged.text_input(key=f"answer_{item['id']}").set_value("Me encontraba mal, pero tenía que ir.")
    next(b for b in judged.button if "Submit" in b.label).click()
    judged.run()
    assert judged.success and not judged.warning and not judged.error and judged.session_state["score"] == 1


def test_all_feedback_messages_are_in_one_language():
    import inspect
    block = inspect.getsource(sd.run_drill)
    for spanish in ("Ojo con la tilde", "¡Correcto!", "La respuesta:", "Respuesta modelo", "Con pista", "No se pudo consultar"):
        assert spanish not in block
    assert "Ojo con la tilde" not in inspect.getsource(sd)


# --- subject pronouns without Claude ------------------------------------------------------

def test_added_subject_pronoun_is_accepted_when_the_english_sentence_names_the_subject():
    spoke = item("Hablé con mi jefe ayer.", prompt="Translate to Spanish (preterite): I spoke with my boss yesterday.")
    assert sd.check_answer("Yo hablé con mi jefe ayer.", spoke)[0] and sd.check_answer("hablé con mi jefe ayer", spoke)[0]
    assert not sd.check_answer("Él hablé con mi jefe ayer.", spoke)[0]                 # not the subject of the sentence
    assert sd.check_answer("Yo hable con mi jefe ayer.", spoke) == (True, "Hablé con mi jefe ayer.", True)  # accent: yellow
    we = item("Vivíamos en Madrid.", prompt="Translate to Spanish (imperfect): We used to live in Madrid.")
    assert sd.check_answer("Nosotros vivíamos en Madrid.", we)[0] and sd.check_answer("Nosotras vivíamos en Madrid", we)[0]
    assert not sd.check_answer("Yo vivíamos en Madrid.", we)[0]
    she = item("Estaba cansada.", prompt="Translate to Spanish (imperfect): She was tired.")
    assert sd.check_answer("Ella estaba cansada.", she)[0] and not sd.check_answer("Él estaba cansada.", she)[0]
    you = item("Querías ir.", prompt="Translate to Spanish (imperfect): You wanted to go.")
    assert sd.check_answer("Tú querías ir.", you)[0] and not sd.check_answer("Yo querías ir.", you)[0]
    no_subject = item("Llovía mucho.", prompt="Translate to Spanish (imperfect): It was raining a lot.")
    assert not sd.check_answer("Yo llovía mucho.", no_subject)[0]


# --- slash shorthand -------------------------------------------------------------------------

@pytest.mark.parametrize("raw,expected", [
    ("trabajador/a", ["trabajador", "trabajadora"]),
    ("inglés/a", ["inglés", "inglesa"]),                          # the accent goes: not "inglésa"
    ("gruñón/a", ["gruñón", "gruñona"]),
    ("jefe/a", ["jefe", "jefa"]),
    ("cansado/a", ["cansado", "cansada"]),
    ("el trabajador/a", ["el trabajador", "la trabajadora"]),     # the article follows the gender
    ("un inglés/a", ["un inglés", "una inglesa"]),
    ("el/la estudiante", ["el estudiante", "la estudiante"]),      # not just "el"
    ("la/el cliente", ["la cliente", "el cliente"]),
    ("el apartamento/piso", ["el apartamento", "el piso"]),
    ("Él es trabajador/a.", ["Él es trabajador.", "Él es trabajadora."]),
])
def test_split_alternates_slash_shorthand(raw, expected):
    assert sd.split_alternates(raw) == expected


def test_slash_shorthand_in_a_sentence_never_accepts_a_bare_letter():
    target = item("Él es trabajador/a.")
    assert sd.check_answer("Él es trabajadora", target)[0] and sd.check_answer("Él es trabajador.", target)[0]
    assert not sd.check_answer("Él es a.", target)[0] and not sd.check_answer("es a", target)[0]
    assert "Él es a." not in sd.sentence_forms("Él es trabajador/a.")
    assert sd.sentence_forms("Para ser honesto/a.")[:2] == ["Para ser honesto.", "Para ser honesta."]


def test_unsent_writes_survive_a_reload_of_the_module(turso, monkeypatch, tmp_path):
    import importlib
    monkeypatch.setattr(progress, "RETRY_AFTER_SECONDS", 30)
    monkeypatch.setattr(progress, "_unsent", [])
    monkeypatch.setattr(progress, "_restored", True)
    t0 = datetime(2026, 1, 1, 12)
    progress.record_attempt(item("uno"), False, now=t0)
    turso.fail_next = 1
    assert progress.record_attempt(item("dos"), False, now=t0) is False
    assert progress.set_lt_done(6) is False                                       # during the pause
    assert progress.unsent_count() == 2 and (tmp_path / "unsent_writes.json").exists()
    importlib.reload(progress)           # a redeploy of the running app loads a fresh copy of the module
    try:
        assert progress.unsent_count() == 2                                       # read back from the file
        monkeypatch.setattr(progress, "_paused_until", None)
        monkeypatch.setattr(progress, "RETRY_AFTER_SECONDS", 0)
        assert progress.due_count(now=t0) == 2                                    # sent first, in order
        assert progress.unsent_count() == 0 and not (tmp_path / "unsent_writes.json").exists()
        assert [a["target_form"] for a in progress.export_backup()["attempts"]] == ["uno", "dos"]
        assert progress.lt_done() == {6}
    finally:
        importlib.reload(progress)


def test_a_damaged_queue_file_is_ignored(turso, monkeypatch, tmp_path):
    monkeypatch.setattr(progress, "_unsent", [])
    monkeypatch.setattr(progress, "_restored", False)
    (tmp_path / "unsent_writes.json").write_text("{not json")
    assert progress.unsent_count() == 0
    monkeypatch.setattr(progress, "_restored", False)
    (tmp_path / "unsent_writes.json").write_text('[[["INSERT INTO lt_done (track) VALUES (?)", [9]]]]')
    assert progress.unsent_count() == 1 and progress.due_count() == 0 and progress.lt_done() == {9}


@pytest.mark.parametrize("raw,expected", [
    ("comer(se)", ["comerse", "comer"]),
    ("participar (en)", ["participar", "participar en"]),
    ("el maestro (de obra)", ["el maestro", "el maestro de obra"]),
    ("estar acostumbrado/a (a)", ["estar acostumbrado", "estar acostumbrada",
                                  "estar acostumbrado a", "estar acostumbrada a"]),
    ("hace (+ time)", ["hace"]),                                   # a note, not an answer
])
def test_optional_parts_are_accepted_with_and_without(raw, expected):
    assert sd.split_alternates(raw) == expected


def test_verb_flashcards_accept_the_plain_and_the_reflexive_verb():
    card = next(c for c in flashcards.load_cards() if c["spanish"] == "comer(se)")
    quiz = flashcards.quiz_item(card, sd.split_alternates)
    assert sd.check_answer("comer", quiz)[0] and sd.check_answer("comerse", quiz)[0]


def test_streak_and_days_follow_the_learners_clock(db):
    # New York, practising Mon 10:00, Tue 21:00 and Wed 21:00; stored in UTC, where the last two are the next day.
    for utc in (datetime(2026, 12, 7, 15), datetime(2026, 12, 9, 2), datetime(2026, 12, 10, 2)):
        progress.record_attempt(item("fui"), True, now=utc)
    now = datetime(2026, 12, 10, 2, 30)
    assert progress.stats(now=now)["streak"] == 2                                  # what the server's days say
    local = progress.stats(now=now, tz="America/New_York")
    assert local["streak"] == 3
    assert [n for _, n in local["daily"][-3:]] == [1, 1, 1] and str(local["daily"][-1][0]) == "2026-12-09"
    assert progress.stats(now=now, tz="Not/AZone")["streak"] == 2                  # unknown zone: no crash


def test_attempts_are_stored_in_utc(db):
    from datetime import timezone
    progress.record_attempt(item("fui"), True)
    stored = datetime.fromisoformat(progress.export_backup()["attempts"][0]["ts"])
    assert stored.tzinfo is None and abs(datetime.now(timezone.utc).replace(tzinfo=None) - stored) < timedelta(minutes=1)


def test_connector_questions_show_what_the_sentence_means():
    data = {x["sentence"]: x for x in pattern_modules.load("conectores")["fill_in"]}
    fill_ins = [i for i in pattern_modules.items("conectores") if i["exercise_type"] == "conectores_fill_in"]
    assert fill_ins and all(any(s in i["prompt"] and f"({x['english']})" in i["prompt"] for s, x in data.items())
                            for i in fill_ins)
    other = [i for i in pattern_modules.items("pasiva_ser") if i["exercise_type"] == "pasiva_ser_fill_in"]
    english = [x["english"] for x in pattern_modules.load("pasiva_ser")["fill_in"]]
    assert not any(e in i["prompt"] for e in english for i in other)               # only where a module asks for it


def test_data_check_catches_missing_contractions(tmp_path):
    import json as _json
    doc = _json.load(open(os.path.join(pattern_modules.GRAMMAR_DIR, "connectors.json"), encoding="utf-8"))
    doc["connectors"]["fill_in"][0] = {"sentence": "Llegamos tarde ___ el tráfico.", "answer": "debido a", "english": "x"}
    (tmp_path / "connectors.json").write_text(_json.dumps(doc), encoding="utf-8")
    assert any("contract" in p for p in pattern_modules.validate("conectores", str(tmp_path)))
