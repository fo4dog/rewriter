import unittest

from app.chunks import (
    chunk_limit_for,
    context_tail,
    extract_facts,
    likely_has_errors,
    should_retry,
    split_chunks,
)
from app.styles import get_style, list_styles
from app.llm import answer_limit, estimate_tokens, fit_anchor, fit_num_ctx
from app.proofread_guard import constrain_proofread, is_inflection, restore_guillemets
from app.terms import matching_terms, protect_terms, restore_terms


class ChunkTests(unittest.TestCase):
    def test_short_text_stays_one_piece(self) -> None:
        self.assertEqual(split_chunks("Короткий текст.", limit=700), ["Короткий текст."])

    def test_long_text_splits_on_sentences(self) -> None:
        text = "Первое предложение. Второе предложение."
        chunks = split_chunks(text, limit=22)
        self.assertEqual("".join(chunks), text)
        self.assertGreater(len(chunks), 1)

    def test_long_sentence_is_split_without_loss(self) -> None:
        text = "слово " * 30
        text = text.strip()
        chunks = split_chunks(text, limit=40)
        self.assertEqual("".join(chunks), text)
        self.assertTrue(all(len(part) <= 40 for part in chunks))

    def test_context_tail_keeps_the_recent_sentence(self) -> None:
        text = "Старое предложение. " + ("новый текст " * 12)
        tail = context_tail(text, limit=40)
        self.assertNotIn("Старое", tail)
        self.assertTrue(tail.endswith("текст"))

    def test_clean_text_is_not_retried(self) -> None:
        source = "Прирост составил 15% за год."
        self.assertFalse(likely_has_errors(source))
        self.assertFalse(should_retry(source, source, model_changed=False))

    def test_missing_comma_is_retried(self) -> None:
        source = "Он сказал что придет завтра."
        self.assertTrue(should_retry(source, source, model_changed=False))

    def test_paragraphs_stay_whole(self) -> None:
        text = "Первый абзац целиком и без разреза.\nВторой абзац тоже целиком."
        limit = len("Первый абзац целиком и без разреза.\n")
        self.assertEqual(
            split_chunks(text, limit=limit),
            ["Первый абзац целиком и без разреза.\n", "Второй абзац тоже целиком."],
        )

    def test_facts_keep_codes_dates_and_numbers(self) -> None:
        facts = extract_facts("Организация «Север-1» подписала акт А-27 12 марта 2024 года на 50001 рубль.")
        self.assertIn("«Север-1»", facts)
        self.assertIn("А-27", facts)
        self.assertIn("12 марта 2024", facts)
        self.assertTrue(any("50001" in fact for fact in facts))

    def test_names_and_abbreviations_are_facts(self) -> None:
        facts = extract_facts("Выручка выросла. Иван Петров сохранил акт А-27, а МЧС подтвердило.")
        self.assertIn("Иван Петров", facts)
        self.assertIn("А-27", facts)
        self.assertIn("МЧС", facts)
        self.assertNotIn("Выручка", facts)

    def test_short_prompt_uses_smaller_context(self) -> None:
        self.assertEqual(fit_num_ctx("a" * 100), 1024)

    def test_medium_prompt_grows_context(self) -> None:
        self.assertEqual(fit_num_ctx("a" * 2000), 2048)
        self.assertGreater(fit_num_ctx("a" * 2000), fit_num_ctx("a" * 100))

    def test_long_prompt_stays_at_model_limit(self) -> None:
        self.assertEqual(fit_num_ctx("a" * 20000), 4096)

    def test_yaml_context_raises_the_cap(self) -> None:
        import os

        previous = os.environ.get("LLM_NUM_CTX")
        os.environ["LLM_NUM_CTX"] = "8192"
        try:
            self.assertEqual(fit_num_ctx("a" * 100), 1024)
            self.assertEqual(fit_num_ctx("a" * 20000), 8192)
        finally:
            if previous is None:
                os.environ.pop("LLM_NUM_CTX", None)
            else:
                os.environ["LLM_NUM_CTX"] = previous

    def test_wide_context_sends_a_longer_piece(self) -> None:
        self.assertEqual(chunk_limit_for(4096), 3200)
        self.assertEqual(chunk_limit_for(4096, proofread=True), 1400)
        self.assertEqual(chunk_limit_for(60000), 27000)
        self.assertEqual(chunk_limit_for(60000, proofread=True), 8000)
        text = "Абзац про поставку. " * 2000
        self.assertEqual(len(split_chunks(text, limit=chunk_limit_for(60000))), 2)
        self.assertGreater(len(split_chunks(text, limit=chunk_limit_for(4096))), 2)

    def test_answer_stops_before_the_whole_window(self) -> None:
        import os

        previous = os.environ.get("LLM_NUM_CTX")
        os.environ["LLM_NUM_CTX"] = "60000"
        try:
            self.assertEqual(answer_limit(100), 512)
            self.assertEqual(answer_limit(27000), 13114)
            self.assertLess(answer_limit(27000), 60000)
            self.assertLessEqual(estimate_tokens("a" * 3000) + answer_limit(3000, prompt_tokens=estimate_tokens("a" * 3000), window=60000), 60000)
        finally:
            if previous is None:
                os.environ.pop("LLM_NUM_CTX", None)
            else:
                os.environ["LLM_NUM_CTX"] = previous
            os.environ["LLM_NUM_CTX"] = "4096"
            prompt_tokens = estimate_tokens("правило " * 400, "текст " * 800)
            room = answer_limit(4000, prompt_tokens=prompt_tokens, window=4096)
            self.assertLessEqual(prompt_tokens + room + 32, 4096)
            self.assertGreaterEqual(room, 256)
            fitted = fit_anchor("Исходный абзац. " * 400, "Переписанный абзац. " * 200, "Ты редактор.", 4096)
            self.assertTrue(fitted)
            self.assertLessEqual(
                estimate_tokens("Ты редактор.", fitted, "Переписанный абзац. " * 200) + answer_limit(len("Переписанный абзац. " * 200), window=4096) + 48,
                4096,
            )
            if previous is None:
                os.environ.pop("LLM_NUM_CTX", None)
            else:
                os.environ["LLM_NUM_CTX"] = previous

    def test_rejected_edit_is_retried(self) -> None:
        source = "Прирост составил 15% за год."
        self.assertTrue(should_retry(source, source, model_changed=True))


class GuardTests(unittest.TestCase):
    def test_synonym_is_kept(self) -> None:
        self.assertEqual(
            constrain_proofread("Прирост составил 15%", "Рост составил 15%."),
            "Прирост составил 15%",
        )

    def test_spelling_passes(self) -> None:
        self.assertEqual(
            constrain_proofread("протакол заседания", "протокол заседания"),
            "протокол заседания",
        )

    def test_percent_period_is_removed(self) -> None:
        self.assertEqual(constrain_proofread("скидка 15%", "скидка 15%."), "скидка 15%")

    def test_inflection_accepts_ending(self) -> None:
        self.assertTrue(is_inflection("документа", "документ"))
        self.assertTrue(is_inflection("ознакомился", "ознакомились"))

    def test_inflection_rejects_another_word(self) -> None:
        self.assertFalse(is_inflection("прирост", "рост"))
        self.assertFalse(is_inflection("совет", "советник"))

    def test_guillemets_stay_when_model_uses_straight_quotes(self) -> None:
        source = "См. «протокол» и «отдел»."
        self.assertEqual(
            constrain_proofread(source, 'См. "протокол" и "отдел".'),
            source,
        )

    def test_spelling_fix_keeps_guillemets(self) -> None:
        self.assertEqual(
            constrain_proofread("см. «протакол».", 'см. "протокол".'),
            "см. «протокол».",
        )

    def test_restore_guillemets_by_order(self) -> None:
        self.assertEqual(restore_guillemets("A «б»", 'A "б"'), "A «б»")

    def test_grammar_mode_allows_case(self) -> None:
        self.assertEqual(
            constrain_proofread(
                "подписал документа",
                "подписал документ",
                allow_inflection=True,
            ),
            "подписал документ",
        )


class TermTests(unittest.TestCase):
    def test_only_present_terms_match(self) -> None:
        terms = ["Яндекс", "1С", "отдел кадров"]
        self.assertEqual(matching_terms("Справка для Яндекс готова.", terms), ["Яндекс"])

    def test_placeholder_roundtrip(self) -> None:
        protected, mapping = protect_terms("Отчёт для Яндекс готов.", ["Яндекс"])
        self.assertIn("§§TERM0§§", protected)
        self.assertEqual(restore_terms(protected, mapping), "Отчёт для Яндекс готов.")


class StyleTests(unittest.TestCase):
    def test_military_style_is_hidden(self) -> None:
        self.assertFalse(any(style.id == "military" for style in list_styles()))
        style = get_style("military")
        self.assertIsNotNone(style)
        self.assertIn("офицер", style.instruction)


class StatsTests(unittest.TestCase):
    def test_rewrite_count_and_app_like(self) -> None:
        import tempfile
        from pathlib import Path

        import app.stats as stats

        original_dir = stats.DATA_DIR
        original_file = stats.STATS_FILE
        try:
            with tempfile.TemporaryDirectory() as folder:
                folder_path = Path(folder)
                stats.DATA_DIR = folder_path
                stats.STATS_FILE = folder_path / "stats.json"
                self.assertEqual(stats.load_stats(), {"rewrites": 0, "likes": 0})
                self.assertEqual(stats.add_rewrite()["rewrites"], 1)
                self.assertEqual(stats.set_app_like(True)["likes"], 1)
                self.assertEqual(stats.set_app_like(False), {"rewrites": 1, "likes": 0})
        finally:
            stats.DATA_DIR = original_dir
            stats.STATS_FILE = original_file


class FeedbackTests(unittest.TestCase):
    def test_idea_like_and_delete(self) -> None:
        import tempfile
        from pathlib import Path

        import app.feedback as feedback

        original_dir = feedback.DATA_DIR
        original_file = feedback.FEEDBACK_FILE
        try:
            with tempfile.TemporaryDirectory() as folder:
                folder_path = Path(folder)
                feedback.DATA_DIR = folder_path
                feedback.FEEDBACK_FILE = folder_path / "feedback.json"
                idea = feedback.add_idea("", "  Сделать  кнопку крупнее  ")
                self.assertEqual(idea["name"], "")
                self.assertEqual(idea["text"], "Сделать кнопку крупнее")
                self.assertEqual(feedback.set_like(idea["id"], True)["likes"], 1)
                feedback.delete_idea(idea["id"])
                self.assertEqual(feedback.load_ideas(), [])
        finally:
            feedback.DATA_DIR = original_dir
            feedback.FEEDBACK_FILE = original_file


class DocxTests(unittest.TestCase):
    def test_docx_text_ignores_markup(self) -> None:
        import io
        import zipfile
        from xml.sax.saxutils import escape

        from app.docx_text import docx_to_text

        paragraphs = ["Договор № 15.", "Сумма 1200 рублей."]
        body = "".join(
            f"<w:p><w:r><w:b/><w:t>{escape(paragraph)}</w:t></w:r></w:p>" for paragraph in paragraphs
        )
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f"<w:body>{body}</w:body></w:document>"
        )
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("word/document.xml", xml)
        self.assertEqual(docx_to_text(buffer.getvalue()), "Договор № 15.\nСумма 1200 рублей.")

    def test_upload_accepts_encoded_cyrillic_name(self) -> None:
        import io
        import os
        import zipfile
        from urllib.parse import quote

        from fastapi.testclient import TestClient

        from app.main import app

        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>Х5</w:t></w:r></w:p></w:body></w:document>"
        )
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("word/document.xml", xml)
        previous = os.environ.get("MODEL_ADMIN_KEY")
        os.environ["MODEL_ADMIN_KEY"] = "local-admin"
        try:
            response = TestClient(app).post(
                "/api/docx",
                content=buffer.getvalue(),
                headers={
                    "X-Model-Key": "local-admin",
                    "X-Filename": quote("Х5.docx"),
                },
            )
        finally:
            if previous is None:
                os.environ.pop("MODEL_ADMIN_KEY", None)
            else:
                os.environ["MODEL_ADMIN_KEY"] = previous
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["text"], "Х5")
        self.assertEqual(response.json()["body_start"], 0)
        self.assertEqual(response.json()["body_end"], 1)

    def _paragraphs(self, lines: list[str]) -> bytes:
        import io
        import zipfile
        from xml.sax.saxutils import escape

        body = "".join(
            f"<w:p><w:r><w:t>{escape(line)}</w:t></w:r></w:p>" for line in lines
        )
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f"<w:body>{body}</w:body></w:document>"
        )
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("word/document.xml", xml)
        return buffer.getvalue()

    def test_letter_keeps_header_and_ending_out_of_the_middle(self) -> None:
        from app.docx_text import describe_docx

        lines = [
            "Общество «Ромашка»",
            "г. Москва, ул. Лесная, д. 1",
            "Исх. № 15 от 01.03.2024",
            "Директору ООО «Поле»",
            "И. И. Петрову",
            "О поставке оборудования",
            "Направляем вам проект договора на поставку оборудования в первом квартале.",
            "Просим согласовать спецификацию до пятницы.",
            "Приложение: спецификация на 2 л.",
            "Директор",
            "И. И. Сидоров",
        ]
        described = describe_docx(self._paragraphs(lines))
        self.assertIn("Направляем вам проект договора", described["text"])
        self.assertIn("Просим согласовать", described["text"])
        self.assertNotIn("Ромашка", described["text"])
        self.assertNotIn("Исх.", described["text"])
        self.assertNotIn("Петрову", described["text"])
        self.assertNotIn("О поставке", described["text"])
        self.assertNotIn("Приложение", described["text"])
        self.assertNotIn("Сидоров", described["text"])

    def test_plain_text_is_all_middle(self) -> None:
        from app.docx_text import describe_docx

        lines = [
            "Первый абзац рассказывает о погоде на этой неделе.",
            "Второй абзац продолжает ту же мысль и ничего не подписывает.",
        ]
        described = describe_docx(self._paragraphs(lines))
        self.assertEqual(described["body_start"], 0)
        self.assertEqual(described["body_end"], 2)

    def test_saved_docx_keeps_header_and_ending(self) -> None:
        import base64
        import io
        import os
        import zipfile

        from fastapi.testclient import TestClient

        from app.docx_text import apply_docx_middle, docx_to_text
        from app.main import app

        lines = [
            "Общество «Ромашка»",
            "Исх. № 15 от 01.03.2024",
            "Направляем вам проект договора на поставку оборудования в первом квартале.",
            "Директор",
            "И. И. Сидоров",
        ]
        original = self._paragraphs(lines)
        updated = apply_docx_middle(original, 2, 3, "Согласуйте, пожалуйста, проект договора до пятницы.")
        text = docx_to_text(updated)
        self.assertIn("Общество «Ромашка»", text)
        self.assertIn("Исх. № 15", text)
        self.assertIn("Согласуйте, пожалуйста", text)
        self.assertNotIn("Направляем вам проект", text)
        self.assertIn("Директор", text)
        self.assertIn("И. И. Сидоров", text)
        with zipfile.ZipFile(io.BytesIO(original)) as source, zipfile.ZipFile(io.BytesIO(updated)) as saved:
            self.assertIn("Ромашка", source.read("word/document.xml").decode("utf-8"))
            saved_xml = saved.read("word/document.xml").decode("utf-8")
            self.assertIn("Ромашка", saved_xml)
            self.assertIn("Сидоров", saved_xml)
        previous = os.environ.get("MODEL_ADMIN_KEY")
        os.environ["MODEL_ADMIN_KEY"] = "local-admin"
        try:
            refused = TestClient(app).post(
                "/api/docx/file",
                json={
                    "content": base64.b64encode(original).decode("ascii"),
                    "body_start": 2,
                    "body_end": 3,
                    "text": "Новый текст договора для проверки доступа.",
                },
            )
            self.assertEqual(refused.status_code, 403)
            saved = TestClient(app).post(
                "/api/docx/file",
                json={
                    "content": base64.b64encode(original).decode("ascii"),
                    "body_start": 2,
                    "body_end": 3,
                    "text": "Новый текст договора для проверки доступа.",
                },
                headers={"X-Model-Key": "local-admin"},
            )
        finally:
            if previous is None:
                os.environ.pop("MODEL_ADMIN_KEY", None)
            else:
                os.environ["MODEL_ADMIN_KEY"] = previous
        self.assertEqual(saved.status_code, 200)
        self.assertIn("Новый текст договора", docx_to_text(saved.content))
        self.assertIn("Ромашка", docx_to_text(saved.content))
        self.assertIn("Сидоров", docx_to_text(saved.content))


class ProgressTests(unittest.TestCase):
    def test_long_rewrite_reports_every_part(self) -> None:
        import app.llm as llm

        calls: list[tuple[int, int]] = []
        original = llm._complete

        def fake_complete(system: str, user: str, **kwargs) -> str:
            return user.split("Исходный текст:\n", 1)[1]

        llm._complete = fake_complete
        try:
            text = ("Предложение номер один. " * 200).strip()
            self.assertGreater(len(text), 2000)
            result = llm.rewrite_text(
                text,
                get_style("simple"),
                on_progress=lambda done, total, text="": calls.append((done, total)),
            )
            self.assertGreater(calls[0][1], 1)
            self.assertEqual(calls[0], (0, calls[-1][1]))
            self.assertEqual(calls[-1][0], calls[-1][1])
            self.assertIn("Предложение номер один.", result)
        finally:
            llm._complete = original

    def test_clean_proofread_still_asks_the_model(self) -> None:
        import app.llm as llm

        calls: list[str] = []
        original = llm._complete

        def fake_complete(system: str, user: str, **kwargs) -> str:
            calls.append(user)
            return user.split("Исходный текст:\n", 1)[-1]

        llm._complete = fake_complete
        try:
            clean = "Прирост составил 15% за год. Склад находится в Твери."
            self.assertEqual(llm.proofread_text(clean).text, clean)
            self.assertEqual(len(calls), 1)
            llm.proofread_text("Он сказал что придет завтра.")
            self.assertGreaterEqual(len(calls), 2)
            self.assertTrue(any("что" in item for item in calls))
            calls.clear()
            llm.proofread_text(clean, grammar=True)
            self.assertEqual(len(calls), 1)
        finally:
            llm._complete = original

    def test_repeat_penalty_is_off_for_short_prompt(self) -> None:
        import app.llm as llm

        captured: dict = {}
        original = llm._post_ollama

        def fake_post(url: str, payload: dict, settings: object) -> dict:
            captured.update(payload["options"])
            return {"message": {"content": "готово"}}

        llm._post_ollama = fake_post
        try:
            self.assertEqual(llm._complete("sys", "user"), "готово")
        finally:
            llm._post_ollama = original
        self.assertEqual(captured["repeat_penalty"], 1.0)
        self.assertEqual(captured["num_ctx"], 1024)


class LlamaBackendTests(unittest.TestCase):
    def test_kepler_name_selects_llama(self) -> None:
        import os

        import app.llm as llm

        previous = os.environ.get("LLM_BACKEND")
        os.environ["LLM_BACKEND"] = "llama-cpp-kepler:sm35"
        try:
            self.assertEqual(llm.LLMSettings.from_env().backend, "llama")
        finally:
            if previous is None:
                os.environ.pop("LLM_BACKEND", None)
            else:
                os.environ["LLM_BACKEND"] = previous

    def test_llama_chat_uses_openai_endpoint(self) -> None:
        import os

        import app.llm as llm

        captured: dict = {}
        original = llm._post_llama
        previous = os.environ.get("LLM_BACKEND")
        os.environ["LLM_BACKEND"] = "llama"

        def fake_post(url: str, payload: dict, settings: object) -> dict:
            captured["url"] = url
            captured["payload"] = payload
            captured["backend"] = settings.backend
            return {"message": {"content": "готово"}}

        llm._post_llama = fake_post
        try:
            self.assertEqual(llm._complete("sys", "user", strict=True), "готово")
        finally:
            llm._post_llama = original
            if previous is None:
                os.environ.pop("LLM_BACKEND", None)
            else:
                os.environ["LLM_BACKEND"] = previous
        self.assertTrue(captured["url"].endswith("/v1/chat/completions"))
        self.assertEqual(captured["backend"], "llama")
        self.assertEqual(captured["payload"]["repeat_penalty"], 1.0)
        self.assertEqual(captured["payload"]["top_k"], 20)
        self.assertNotIn("options", captured["payload"])
        self.assertNotIn("think", captured["payload"])
        self.assertNotIn("num_ctx", captured["payload"])
        self.assertEqual(captured["payload"]["messages"][0]["role"], "system")

    def test_llama_stream_keeps_answer_and_skips_reasoning(self) -> None:
        import app.llm as llm

        piece, done = llm._event_piece(
            {
                "choices": [
                    {
                        "delta": {"content": "Готово.", "reasoning_content": "думаю"},
                        "finish_reason": "stop",
                    }
                ]
            },
            "llama.cpp",
            "llama",
        )
        self.assertEqual(piece, "Готово.")
        self.assertTrue(done)
        parsed = llm._event_from_line("data: [DONE]")
        self.assertEqual(llm._event_piece(parsed, "llama.cpp", "llama"), ("", True))

    def test_llama_model_list_uses_ids(self) -> None:
        import app.llm as llm

        models = llm._models_from_payload(
            {"data": [{"id": "t-lite.gguf", "meta": {"size": 12}}]},
            "llama",
        )
        self.assertEqual(models, [{"name": "t-lite.gguf", "size": 12}])


class VlmBackendTests(unittest.TestCase):
    def test_vllm_name_selects_vlm(self) -> None:
        import os

        import app.llm as llm

        previous = os.environ.get("LLM_BACKEND")
        os.environ["LLM_BACKEND"] = "vllm"
        try:
            self.assertEqual(llm.LLMSettings.from_env().backend, "vlm")
            self.assertEqual(llm._service_name("vlm"), "VLM")
        finally:
            if previous is None:
                os.environ.pop("LLM_BACKEND", None)
            else:
                os.environ["LLM_BACKEND"] = previous

    def test_vlm_chat_uses_openai_endpoint(self) -> None:
        import os

        import app.llm as llm

        captured: dict = {}
        original = llm._post_llama
        previous = os.environ.get("LLM_BACKEND")
        os.environ["LLM_BACKEND"] = "vlm"

        def fake_post(url: str, payload: dict, settings: object) -> dict:
            captured["url"] = url
            captured["payload"] = payload
            captured["backend"] = settings.backend
            return {"message": {"content": "готово"}}

        llm._post_llama = fake_post
        try:
            self.assertEqual(llm._complete("sys", "user", strict=True), "готово")
        finally:
            llm._post_llama = original
            if previous is None:
                os.environ.pop("LLM_BACKEND", None)
            else:
                os.environ["LLM_BACKEND"] = previous
        self.assertTrue(captured["url"].endswith("/v1/chat/completions"))
        self.assertEqual(captured["backend"], "vlm")
        self.assertEqual(captured["payload"]["repetition_penalty"], 1.0)
        self.assertNotIn("repeat_penalty", captured["payload"])
        self.assertEqual(captured["payload"]["top_k"], 20)
        self.assertNotIn("num_ctx", captured["payload"])
        self.assertGreaterEqual(captured["payload"]["max_tokens"], 256)
        self.assertLess(captured["payload"]["max_tokens"], 60000)

    def test_qwen_on_vllm_disables_thinking(self) -> None:
        import os

        import app.llm as llm

        captured: dict = {}
        original = llm._post_llama
        previous = os.environ.get("LLM_BACKEND")
        os.environ["LLM_BACKEND"] = "vlm"

        def fake_post(url: str, payload: dict, settings: object) -> dict:
            captured["payload"] = payload
            return {"message": {"content": "готово"}}

        llm._post_llama = fake_post
        try:
            self.assertEqual(llm._complete("sys", "user", model="Qwen3-VL-32B-AWQ"), "готово")
            self.assertEqual(llm._complete("sys", "user", model="local-model"), "готово")
        finally:
            llm._post_llama = original
            if previous is None:
                os.environ.pop("LLM_BACKEND", None)
            else:
                os.environ["LLM_BACKEND"] = previous
        self.assertEqual(captured["payload"]["model"], "local-model")
        self.assertNotIn("chat_template_kwargs", captured["payload"])

    def test_qwen_request_carries_thinking_switch(self) -> None:
        import os

        import app.llm as llm

        captured: dict = {}
        original = llm._post_llama
        previous = os.environ.get("LLM_BACKEND")
        os.environ["LLM_BACKEND"] = "vlm"

        def fake_post(url: str, payload: dict, settings: object) -> dict:
            captured["payload"] = payload
            return {"message": {"content": "готово"}}

        llm._post_llama = fake_post
        try:
            llm._complete("sys", "user", model="Qwen3-VL-32B-AWQ")
        finally:
            llm._post_llama = original
            if previous is None:
                os.environ.pop("LLM_BACKEND", None)
            else:
                os.environ["LLM_BACKEND"] = previous
        self.assertEqual(captured["payload"]["chat_template_kwargs"], {"enable_thinking": False})

    def test_vision_parts_become_text(self) -> None:
        import app.llm as llm

        piece, done = llm._event_piece(
            {
                "choices": [
                    {
                        "delta": {
                            "content": [{"type": "text", "text": "Готово."}],
                            "reasoning_content": "думаю",
                        },
                        "finish_reason": "stop",
                    }
                ]
            },
            "VLM",
            "vlm",
        )
        self.assertEqual(piece, "Готово.")
        self.assertTrue(done)

    def test_single_loaded_model_replaces_a_missing_name(self) -> None:
        import os

        import app.llm as llm

        previous = os.environ.get("LLM_BACKEND")
        os.environ["LLM_BACKEND"] = "vlm"
        original = llm.list_installed_models

        def fake_models() -> list[dict[str, str | int]]:
            return [{"name": "QuantTrio/Qwen3-VL-32B-Instruct-AWQ", "size": 0}]

        llm.list_installed_models = fake_models
        try:
            self.assertEqual(
                llm.running_model("t-tech/T-lite-it-2.1:q4_K_M"),
                "QuantTrio/Qwen3-VL-32B-Instruct-AWQ",
            )
        finally:
            llm.list_installed_models = original
            if previous is None:
                os.environ.pop("LLM_BACKEND", None)
            else:
                os.environ["LLM_BACKEND"] = previous

    def test_server_window_caps_the_request(self) -> None:
        import os

        import app.llm as llm

        saved = {
            "LLM_BACKEND": os.environ.get("LLM_BACKEND"),
            "LLM_NUM_CTX": os.environ.get("LLM_NUM_CTX"),
        }
        os.environ["LLM_BACKEND"] = "vlm"
        os.environ["LLM_NUM_CTX"] = "60000"
        previous_live = llm._live_context_tokens
        llm._live_context_tokens = 60000
        original = llm.list_installed_models
        llm.list_installed_models = lambda: []
        try:
            self.assertEqual(llm.request_context(), 60000)
            llm._live_context_tokens = 32768
            self.assertEqual(llm.request_context(), 32768)
            self.assertEqual(llm._context_from_payload({"data": [{"id": "q", "max_model_len": 60000}]}, "vlm"), 60000)
        finally:
            llm.list_installed_models = original
            llm._live_context_tokens = previous_live
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value

    def test_vlm_model_list_uses_ids(self) -> None:
        import app.llm as llm

        models = llm._models_from_payload({"data": [{"id": "t-lite"}]}, "vlm")
        self.assertEqual(models, [{"name": "t-lite", "size": 0}])

    def test_model_report_names_the_loaded_model(self) -> None:
        import os

        import app.llm as llm

        saved = {key: os.environ.get(key) for key in ("LLM_BACKEND", "LLM_MODEL", "LLM_REWRITE_MODEL")}
        os.environ["LLM_BACKEND"] = "vlm"
        os.environ["LLM_MODEL"] = "Qwen3-VL-32B-AWQ"
        os.environ["LLM_REWRITE_MODEL"] = "Qwen3-VL-32B-AWQ"
        original = llm.list_installed_models
        llm.list_installed_models = lambda: [{"name": "QuantTrio/Qwen3-VL-32B-Instruct-AWQ", "size": 0}]
        try:
            report = llm.model_report()
        finally:
            llm.list_installed_models = original
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
        self.assertEqual(report["ok"], "no")
        self.assertEqual(report["configured"], "Qwen3-VL-32B-AWQ")
        self.assertEqual(report["running"], "QuantTrio/Qwen3-VL-32B-Instruct-AWQ")
        self.assertIn("QuantTrio/Qwen3-VL-32B-Instruct-AWQ", report["detail"])


class NoteTests(unittest.TestCase):
    def test_note_is_added_before_the_source(self) -> None:
        from app.prompts import build_user_prompt
        from app.styles import get_style

        prompt = build_user_prompt("Абзац про поставку.", get_style("simple"), note="Сделай первый абзац короче.")
        self.assertIn("Сделай первый абзац короче.", prompt)
        self.assertIn("поменяй только эту часть", prompt)
        self.assertLess(prompt.index("Сделай первый абзац короче."), prompt.index("Исходный текст:"))
        self.assertIn("Абзац про поставку.", prompt)

    def test_note_without_a_previous_result_still_reaches_the_model(self) -> None:
        import app.llm as llm
        from app.styles import get_style

        prompts: list[str] = []
        original = llm._complete

        def fake_complete(system: str, user: str, **kwargs) -> str:
            prompts.append(user)
            return "Короткий первый абзац. Второй абзац на месте."

        llm._complete = fake_complete
        try:
            llm.rewrite_text(
                "Длинный первый абзац про поставку. Второй абзац про склад.",
                get_style("simple"),
                note="Сделай первый абзац короче.",
            )
        finally:
            llm._complete = original
        self.assertIn("Сделай первый абзац короче.", prompts[0])
        self.assertIn("Длинный первый абзац про поставку.", prompts[0])
        self.assertNotIn("Текст, который нужно поправить", prompts[0])

    def test_an_ignored_comment_is_asked_again(self) -> None:
        import app.llm as llm
        from app.styles import get_style

        prompts: list[str] = []
        answers = iter(
            [
                "Длинный первый абзац про поставку. Второй абзац про склад.",
                "Короткий первый абзац. Второй абзац про склад.",
            ]
        )
        original = llm._complete

        def fake_complete(system: str, user: str, **kwargs) -> str:
            prompts.append(user)
            return next(answers)

        llm._complete = fake_complete
        try:
            result = llm.rewrite_text(
                "Длинный первый абзац про поставку. Второй абзац про склад.",
                get_style("simple"),
                note="Сделай первый абзац короче.",
            )
        finally:
            llm._complete = original
        self.assertEqual(len(prompts), 2)
        self.assertIn("без изменений", prompts[1])
        self.assertEqual(result, "Короткий первый абзац. Второй абзац про склад.")

    def _rewrite_with(self, answers: list[str], text: str, note: str, revision: str = "") -> tuple[str, list[str]]:
        import app.llm as llm
        from app.styles import get_style

        prompts: list[str] = []
        replies = iter(answers)
        original = llm._complete

        def fake_complete(system: str, user: str, **kwargs) -> str:
            prompts.append(user)
            return next(replies)

        llm._complete = fake_complete
        try:
            result = llm.rewrite_text(text, get_style("simple"), note=note, revision=revision)
        finally:
            llm._complete = original
        return result, prompts

    def test_comment_restores_a_lost_date(self) -> None:
        result, prompts = self._rewrite_with(
            ["Поставка прошла в срок.", "Поставка 12.03.2025 прошла в срок."],
            "Поставка 12.03.2025 прошла вовремя.",
            "Сделай официальнее.",
        )
        self.assertEqual(len(prompts), 2)
        self.assertIn("12.03.2025", prompts[1].split("Прошлая попытка потеряла")[1])
        self.assertIn("12.03.2025", result)

    def test_comment_may_cut_or_change_facts(self) -> None:
        _, cut = self._rewrite_with(["Поставка прошла."], "Поставка 12.03.2025 прошла.", "Убери дату.")
        self.assertEqual(len(cut), 1)
        _, named = self._rewrite_with(
            ["Поставка 13.03.2025 прошла."],
            "Поставка 12.03.2025 прошла.",
            "Замени 12.03.2025 на 13.03.2025.",
        )
        self.assertEqual(len(named), 1)

    def test_revision_equal_to_source_is_sent_once(self) -> None:
        text = "Абзац про поставку на склад."
        _, prompts = self._rewrite_with(["Абзац про поставку на большой склад."], text, "Добавь слово большой.", revision=text)
        self.assertEqual(prompts[0].count(text), 1)
        self.assertNotIn("Первоначальный текст", prompts[0])
        self.assertIn("уже применён", prompts[0])

    def test_finished_block_is_shown_without_the_draft(self) -> None:
        import app.llm as llm
        from app.styles import get_style

        seen: list[str] = []
        original = llm._complete

        def fake_complete(system: str, user: str, **kwargs) -> str:
            return "Готовый абзац."

        llm._complete = fake_complete
        try:
            llm.rewrite_text("Абзац про поставку.", get_style("simple"), on_progress=lambda done, total, text=None: seen.append(text or ""))
        finally:
            llm._complete = original
        self.assertFalse(any("Черновик" in item for item in seen))
        self.assertTrue(seen[-1].endswith("Готовый абзац."))

    def test_rewrite_request_passes_the_comment(self) -> None:
        import app.llm as llm
        from fastapi.testclient import TestClient

        from app import main

        prompts: list[str] = []
        original = llm._complete
        original_add = main.add_rewrite

        def fake_complete(system: str, user: str, **kwargs) -> str:
            prompts.append(user)
            return "Короткий первый абзац. Второй абзац на месте."

        llm._complete = fake_complete
        main.add_rewrite = lambda: {"rewrites": 1}
        main._reset_model_queue()
        try:
            response = TestClient(main.app).post(
                "/api/rewrite",
                json={
                    "text": "Длинный первый абзац про поставку. Второй абзац про склад.",
                    "style": "simple",
                    "note": "Сделай первый абзац короче.",
                    "request_id": "note-reaches-model",
                },
            )
        finally:
            llm._complete = original
            main.add_rewrite = original_add
            main._reset_model_queue()
        self.assertEqual(response.status_code, 200)
        self.assertIn("Сделай первый абзац короче.", prompts[0])
        self.assertIn("поменяй только эту часть", prompts[0])

    def test_comment_highlights_against_the_previous_result(self) -> None:
        import json

        from fastapi.testclient import TestClient

        from app import main

        original = main.rewrite_text
        original_add = main.add_rewrite

        def fake(text, style, terms, model, on_progress=None, **kwargs) -> str:
            return "Новый абзац. Второй остался."

        main.rewrite_text = fake
        main.add_rewrite = lambda: {"rewrites": 0}
        main._reset_model_queue()
        try:
            response = TestClient(main.app).post(
                "/api/rewrite",
                json={
                    "text": "Совсем другой исходник.",
                    "revision": "Старый абзац. Второй остался.",
                    "note": "короче",
                    "style": "simple",
                    "request_id": "hl-base",
                },
            )
        finally:
            main.rewrite_text = original
            main.add_rewrite = original_add
            main._reset_model_queue()
        self.assertEqual(response.status_code, 200)
        lines = [json.loads(line) for line in response.text.splitlines() if line.strip()]
        result = next(item for item in lines if item["type"] == "result")
        unchanged = "".join(segment["text"] for segment in result["segments"] if not segment["kind"])
        self.assertIn("Второй остался", unchanged)

    def test_comment_on_rewritten_text_edits_the_result(self) -> None:
        import app.llm as llm
        from app.styles import get_style

        prompts: list[str] = []
        original = llm._complete

        def fake_complete(system: str, user: str, **kwargs) -> str:
            prompts.append(user)
            return "Новый первый абзац про поставку."

        llm._complete = fake_complete
        try:
            result = llm.rewrite_text(
                "Старый исходный абзац про поставку.",
                get_style("simple"),
                note="Перепиши первый абзац ещё раз.",
                revision="Уже переписанный абзац про поставку.",
            )
        finally:
            llm._complete = original
        self.assertIn("Перепиши первый абзац ещё раз.", prompts[0])
        self.assertIn("Уже переписанный абзац про поставку.", prompts[0])
        self.assertIn("Старый исходный абзац про поставку.", prompts[0])
        self.assertIn("Текст, который нужно поправить:", prompts[0])
        self.assertIn("Не переписывай текст заново", prompts[0])
        self.assertEqual(result, "Новый первый абзац про поставку.")

    def test_revision_without_a_note_rewrites_the_source(self) -> None:
        import app.llm as llm
        from app.styles import get_style

        prompts: list[str] = []
        original = llm._complete

        def fake_complete(system: str, user: str, **kwargs) -> str:
            prompts.append(user)
            return "Свежий вариант про поставку."

        llm._complete = fake_complete
        try:
            llm.rewrite_text(
                "Старый исходный абзац про поставку.",
                get_style("simple"),
                revision="Уже переписанный абзац про поставку.",
            )
        finally:
            llm._complete = original
        self.assertIn("Старый исходный абзац про поставку.", prompts[0])
        self.assertNotIn("Уже переписанный", prompts[0])

    def test_note_longer_than_the_limit_is_rejected(self) -> None:
        from pydantic import ValidationError

        from app.main import RewriteRequest

        with self.assertRaises(ValidationError):
            RewriteRequest(text="Абзац.", style="simple", note="а" * 2001)


class OllamaFileTests(unittest.TestCase):
    def test_address_without_scheme_becomes_http(self) -> None:
        import os
        from pathlib import Path
        import tempfile

        import app.connection as connection

        saved = {key: os.environ.get(key) for key in (
            "LLM_BACKEND",
            "LLM_BASE_URL",
            "LLM_MODEL",
            "LLM_REWRITE_MODEL",
            "LLM_PROOFREAD_MODEL",
            "LLM_NUM_CTX",
            "LLM_TIMEOUT",
            "MODEL_ADMIN_KEY",
        )}
        try:
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "ollama.txt"
                path.write_text("address=192.168.254.20:11434\nmodel=t-lite\nport=8184\n", encoding="utf-8")
                port = connection.apply_connection(path)
            self.assertEqual(port, 8184)
            self.assertEqual(os.environ["LLM_BACKEND"], "ollama")
            self.assertEqual(os.environ["LLM_BASE_URL"], "http://192.168.254.20:11434")
            self.assertEqual(os.environ["LLM_REWRITE_MODEL"], "t-lite")
            self.assertEqual(os.environ["LLM_NUM_CTX"], "4096")
            self.assertEqual(os.environ["LLM_TIMEOUT"], "600")
        finally:
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value

    def test_vlm_backend_in_the_connection_file(self) -> None:
        import os
        from pathlib import Path
        import tempfile

        import app.connection as connection

        saved = {key: os.environ.get(key) for key in ("LLM_BACKEND", "LLM_BASE_URL", "LLM_MODEL", "LLM_NUM_CTX", "LLM_TIMEOUT")}
        try:
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "ollama.txt"
                path.write_text("backend=vllm\naddress=http://192.168.254.20:8000\n", encoding="utf-8")
                connection.apply_connection(path)
            self.assertEqual(os.environ["LLM_BACKEND"], "vlm")
            self.assertEqual(os.environ["LLM_BASE_URL"], "http://192.168.254.20:8000")
            self.assertEqual(os.environ["LLM_NUM_CTX"], "60000")
            self.assertEqual(os.environ["LLM_TIMEOUT"], "1200")
        finally:
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value

    def test_comments_and_blank_lines_are_skipped(self) -> None:
        import app.connection as connection

        values = connection.parse_connection("# comment\n\naddress=http://10.0.0.5:11434\n")
        self.assertEqual(values, {"address": "http://10.0.0.5:11434"})


class StreamPlainTests(unittest.TestCase):
    def test_rewrite_stream_is_not_gzipped(self) -> None:
        import asyncio

        from app.main import _PlainStream

        seen: dict = {}

        async def app(scope, receive, send):
            seen["headers"] = scope["headers"]

        async def run() -> None:
            await _PlainStream(app)(
                {
                    "type": "http",
                    "path": "/api/rewrite",
                    "headers": [(b"accept-encoding", b"gzip"), (b"host", b"x")],
                },
                None,
                None,
            )

        asyncio.run(run())
        self.assertEqual(seen["headers"], [(b"host", b"x")])


class TableTests(unittest.TestCase):
    def _docx(self, body: str) -> bytes:
        import io
        import zipfile

        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f"<w:body>{body}</w:body></w:document>"
        )
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("word/document.xml", xml)
        return buffer.getvalue()

    def test_docx_table_stays_a_grid(self) -> None:
        from app.docx_text import docx_to_text

        def cell(*paragraphs: str) -> str:
            body = "".join(f"<w:p><w:r><w:t>{item}</w:t></w:r></w:p>" for item in paragraphs)
            return f"<w:tc>{body}</w:tc>"

        def row(*values: str) -> str:
            return "<w:tr>" + "".join(cell(value) for value in values) + "</w:tr>"

        table = (
            "<w:tbl>"
            + row("Показатель", "2023", "2024")
            + row("Выручка, трлн руб.", "1,31", "1,45")
            + row("Чистая прибыль, млрд руб.", "21,2", "24,0")
            + "</w:tbl>"
        )
        second = (
            "<w:tbl><w:tr>"
            + cell("")
            + cell("Первая строка ячейки.", "Вторая строка ячейки.")
            + "</w:tr></w:tbl>"
        )
        body = (
            "<w:p><w:r><w:t>До таблицы: выручка выросла.</w:t></w:r></w:p>"
            + table
            + "<w:p><w:r><w:t>После таблицы: маржа не решена.</w:t></w:r></w:p>"
            + second
        )
        text = docx_to_text(self._docx(body))
        self.assertIn("До таблицы: выручка выросла.", text)
        self.assertIn("После таблицы: маржа не решена.", text)
        self.assertIn("Показатель\t2023\t2024", text)
        self.assertIn("Выручка, трлн руб.\t1,31\t1,45", text)
        self.assertIn("Чистая прибыль, млрд руб.\t21,2\t24,0", text)
        self.assertIn("Первая строка ячейки.\u2028Вторая строка ячейки.", text)
        self.assertTrue(text.index("До таблицы") < text.index("§§TABLE") < text.index("После таблицы"))

    def test_table_marker_is_restored_even_if_the_model_drops_it(self) -> None:
        from app.tables import protect_tables, restore_tables

        source = "Вступление.\n\n§§TABLE\nА\t1\nБ\t2\n§§ENDTABLE\n\nЗаключение."
        shielded, tables = protect_tables(source)
        self.assertNotIn("А\t1", shielded)
        self.assertIn("§§TABLE0§§", shielded)
        self.assertEqual(restore_tables(shielded, tables), source)
        dropped = shielded.replace("§§TABLE0§§", "")
        restored = restore_tables(dropped, tables)
        self.assertIn("А\t1", restored)
        self.assertIn("§§ENDTABLE", restored)

    def test_rewrite_does_not_send_table_cells(self) -> None:
        import app.llm as llm
        from app.styles import get_style

        prompts: list[str] = []
        original = llm._complete

        def fake_complete(system: str, user: str, **kwargs) -> str:
            prompts.append(user)
            return user.split("Исходный текст:\n", 1)[1].replace("выросла", "увеличилась")

        llm._complete = fake_complete
        try:
            source = (
                "До таблицы: выручка выросла.\n"
                "§§TABLE\nПоказатель\t2023\nВыручка\t1,31\n§§ENDTABLE\n"
                "После таблицы: маржа не решена."
            )
            result = llm.rewrite_text(source, get_style("simple"))
        finally:
            llm._complete = original
        self.assertTrue(prompts)
        self.assertNotIn("1,31", prompts[0])
        self.assertIn("§§TABLE0§§", prompts[0])
        self.assertIn("Показатель\t2023", result)
        self.assertIn("Выручка\t1,31", result)
        self.assertIn("увеличилась", result)


class FactRepairTests(unittest.TestCase):
    def test_dropped_code_is_requested_once_more(self) -> None:
        import app.llm as llm

        calls: list[str] = []
        original = llm._complete

        def fake_complete(system: str, user: str, **kwargs) -> str:
            calls.append(user)
            body = user.split("Исходный текст:\n", 1)[1]
            if len(calls) == 1:
                return body.replace("А-27", "")
            return body

        llm._complete = fake_complete
        try:
            result = llm.rewrite_text("Акт А-27 остаётся в силе.", get_style("simple"))
        finally:
            llm._complete = original
        self.assertEqual(len(calls), 2)
        self.assertIn("А-27", calls[1])
        self.assertIn("А-27", result)

    def test_kept_fact_is_not_retried(self) -> None:
        import app.llm as llm

        calls: list[str] = []
        original = llm._complete

        def fake_complete(system: str, user: str, **kwargs) -> str:
            calls.append(user)
            return user.split("Исходный текст:\n", 1)[1]

        llm._complete = fake_complete
        try:
            result = llm.rewrite_text("Акт А-27 остаётся в силе.", get_style("simple"))
        finally:
            llm._complete = original
        self.assertEqual(len(calls), 1)
        self.assertIn("А-27", result)

    def test_typo_is_sent_to_proofread(self) -> None:
        self.assertTrue(likely_has_errors("В протаколе указана дата."))
        self.assertFalse(likely_has_errors("Прирост составил 15% за год. Склад находится в Твери."))
        self.assertFalse(likely_has_errors("Протокол лежит в агентстве."))

    def test_dropped_name_is_retried_once(self) -> None:
        import app.llm as llm

        calls: list[str] = []
        original = llm._complete

        def fake_complete(system: str, user: str, **kwargs) -> str:
            calls.append(user)
            body = user.split("Исходный текст:\n", 1)[1]
            if len(calls) == 1:
                return body.replace("Иван Петров", "он").replace("А-27", "")
            return body

        llm._complete = fake_complete
        try:
            result = llm.rewrite_text("Иван Петров подписал акт А-27.", get_style("simple"))
        finally:
            llm._complete = original
        self.assertEqual(len(calls), 2)
        self.assertIn("Иван Петров", result)
        self.assertIn("А-27", result)

    def test_dropped_sentence_start_is_not_retried(self) -> None:
        import app.llm as llm

        calls: list[str] = []
        original = llm._complete

        def fake_complete(system: str, user: str, **kwargs) -> str:
            calls.append(user)
            return "Отдел вырос за год."

        llm._complete = fake_complete
        try:
            llm.rewrite_text("Выручка отдела выросла за год.", get_style("simple"))
        finally:
            llm._complete = original
        self.assertEqual(len(calls), 1)

    def test_comment_reaches_proofread_and_grammar(self) -> None:
        import app.llm as llm

        prompts: list[str] = []
        original = llm._complete

        def fake_complete(system: str, user: str, **kwargs) -> str:
            prompts.append(user)
            return user.split("Исходный текст:\n", 1)[1]

        llm._complete = fake_complete
        try:
            clean = "Прирост составил 15% за год. Склад находится в Твери."
            spelling = llm.proofread_text(clean, note="Проверь запятые в первом предложении.")
            grammar = llm.proofread_text(
                "Комиссия ознакомился с актом.",
                grammar=True,
                note="Проверь согласование подлежащего.",
            )
        finally:
            llm._complete = original
        self.assertEqual(spelling.text, clean)
        self.assertIn("Проверь запятые", prompts[0])
        self.assertIn("орфографии и пунктуации", prompts[0])
        self.assertIn("Проверь согласование", prompts[1])
        self.assertIn("падежа и согласования", prompts[1])
        self.assertEqual(grammar.text, "Комиссия ознакомился с актом.")

    def test_grammar_check_keeps_a_case_fix(self) -> None:
        import app.llm as llm

        original = llm._complete

        def fake_complete(system: str, user: str, **kwargs) -> str:
            return "Комиссия ознакомилась с актом."

        llm._complete = fake_complete
        try:
            result = llm.proofread_text("Комиссия ознакомился с актом.", grammar=True)
        finally:
            llm._complete = original
        self.assertEqual(result.text, "Комиссия ознакомилась с актом.")

    def test_short_proofread_reaches_the_model(self) -> None:
        import app.llm as llm

        calls: list[str] = []
        original = llm._complete

        def fake_complete(system: str, user: str, **kwargs) -> str:
            calls.append(user)
            return "Комиссия подписала акт."

        llm._complete = fake_complete
        try:
            result = llm.proofread_text("Комисия подписала акт.")
        finally:
            llm._complete = original
        self.assertEqual(len(calls), 1)
        self.assertIn("Комиссия", result.text)

    def test_long_clean_proofread_asks_the_model(self) -> None:
        import app.llm as llm

        calls: list[str] = []
        original = llm._complete

        def fake_complete(system: str, user: str, **kwargs) -> str:
            calls.append(user)
            return user.split("Исходный текст:\n", 1)[-1]

        llm._complete = fake_complete
        try:
            source = "Прирост составил 15% за год. Склад находится в Твери. " * 4
            result = llm.proofread_text(source)
        finally:
            llm._complete = original
        self.assertEqual(len(calls), 1)
        self.assertIn("Прирост составил 15% за год.", result.text)
        self.assertIn("Склад находится в Твери.", result.text)

    def test_ollama_client_skips_the_system_proxy(self) -> None:
        import app.llm as llm

        llm._http_client = None
        client = llm._borrow_client(llm.LLMSettings.from_env())
        self.assertFalse(client.trust_env)

    def test_empty_503_waits_for_the_model_to_load(self) -> None:
        import app.llm as llm

        calls: list[int] = []
        original = llm._post_stream
        original_sleep = llm.time.sleep

        def fake_stream(url: str, payload: dict, settings) -> dict:
            calls.append(1)
            if len(calls) < 4:
                raise llm.LLMError(
                    "Ollama не ответила, код 503. Подождите загрузку модели или перезапустите Ollama.",
                    status_code=503,
                    retryable=True,
                )
            return {"message": {"content": "готово"}}

        llm._post_stream = fake_stream
        llm.time.sleep = lambda _seconds: None
        try:
            result = llm._post_ollama("http://127.0.0.1:11434/api/chat", {"model": "x"}, llm.LLMSettings.from_env())
        finally:
            llm._post_stream = original
            llm.time.sleep = original_sleep
        self.assertEqual(len(calls), 4)
        self.assertEqual(result["message"]["content"], "готово")

    def test_model_error_is_not_retried(self) -> None:
        import app.llm as llm

        calls: list[int] = []
        original = llm._post_stream

        def fake_stream(url: str, payload: dict, settings) -> dict:
            calls.append(1)
            raise llm.LLMError("Ollama отклонила запрос: model not found", status_code=502)

        llm._post_stream = fake_stream
        try:
            with self.assertRaises(llm.LLMError) as caught:
                llm._post_ollama("http://127.0.0.1:11434/api/chat", {"model": "x"}, llm.LLMSettings.from_env())
        finally:
            llm._post_stream = original
        self.assertEqual(len(calls), 1)
        self.assertEqual(caught.exception.status_code, 502)

    def test_connect_error_is_not_retried(self) -> None:
        import httpx

        import app.llm as llm

        calls: list[int] = []
        original = llm._post_stream

        def fake_stream(url: str, payload: dict, settings) -> dict:
            calls.append(1)
            raise llm._transport_failure(httpx.ConnectError("refused"), "Ollama", settings.base_url)

        llm._post_stream = fake_stream
        try:
            with self.assertRaises(llm.LLMError) as caught:
                llm._post_ollama("http://192.0.2.1:11434/api/chat", {"model": "x"}, llm.LLMSettings.from_env())
        finally:
            llm._post_stream = original
        self.assertEqual(len(calls), 1)
        self.assertIn("ollama.txt", caught.exception.message)

    def test_empty_503_message_names_the_code(self) -> None:
        import app.llm as llm

        error = llm._http_failure("Ollama", 503, "")
        self.assertEqual(error.status_code, 503)
        self.assertTrue(error.retryable)
        self.assertIn("код 503", str(error))
        self.assertIn("перезапустите Ollama", str(error))

    def test_dropped_connection_keeps_the_restart_advice(self) -> None:
        import httpx

        import app.llm as llm

        class Broken:
            status_code = 503

            def read(self) -> bytes:
                raise httpx.RemoteProtocolError("Server disconnected")

        error = llm._status_failure(Broken(), "Ollama")
        self.assertEqual(error.status_code, 503)
        self.assertIn("код 503", str(error))
        self.assertIn("перезапустите Ollama", str(error))
        dropped = llm._transport_failure(httpx.RemoteProtocolError("Server disconnected"), "Ollama")
        self.assertEqual(dropped.status_code, 503)
        self.assertTrue(dropped.retryable)
        self.assertIn("не ответила", str(dropped))
        self.assertIn("перезапустите Ollama", str(dropped))
        refused = llm._transport_failure(
            httpx.ConnectError("refused"),
            "Ollama",
            "http://10.0.0.5:11434",
        )
        self.assertEqual(refused.status_code, 503)
        self.assertFalse(refused.retryable)
        self.assertIn("10.0.0.5:11434", str(refused))
        self.assertIn("ollama.txt", str(refused))
        timed_out = llm._transport_failure(httpx.ReadTimeout("timed out"), "Ollama")
        self.assertEqual(timed_out.status_code, 504)

    def test_queue_keeps_order_and_estimates_wait(self) -> None:
        import asyncio

        from app import main

        async def run() -> None:
            main._reset_model_queue()
            order: list[str] = []

            async def job(name: str) -> None:
                ticket = main._Ticket(1000, main.CancelToken())
                self.assertTrue(main._enqueue(ticket))
                while not ticket.turn.is_set():
                    if name == "b":
                        status = main._queue_snapshot(ticket)
                        self.assertGreaterEqual(status["ahead"], 1)
                        self.assertGreater(status["wait"], 0)
                    await asyncio.sleep(0.01)
                order.append(name)
                ticket.acquired = True
                await asyncio.sleep(0.02)
                main._handoff(ticket)

            await asyncio.gather(job("a"), job("b"))
            self.assertEqual(order, ["a", "b"])

        try:
            asyncio.run(run())
            from app import main

            main._reset_model_queue()
            running = main._Ticket(1000, main.CancelToken())
            skipped = main._Ticket(1000, main.CancelToken())
            later = main._Ticket(1000, main.CancelToken())
            self.assertTrue(main._enqueue(running))
            self.assertTrue(main._enqueue(skipped))
            self.assertTrue(main._enqueue(later))
            self.assertEqual(main._queue_snapshot(later)["ahead"], 2)
            main._handoff(skipped)
            self.assertEqual(main._queue_snapshot(later)["ahead"], 1)
            self.assertFalse(main._queue_full())
            for _ in range(main._QUEUE_LIMIT - 1):
                self.assertTrue(main._enqueue(main._Ticket(100, main.CancelToken())))
            self.assertTrue(main._queue_full())
            self.assertFalse(main._enqueue(main._Ticket(100, main.CancelToken())))
            running.acquired = True
            running.started_at = __import__("time").monotonic() - 10
            main._handoff(running)
            self.assertLess(main._seconds_per_1k, 45)
        finally:
            main._reset_model_queue()

    def test_full_queue_is_refused(self) -> None:
        from fastapi.testclient import TestClient

        from app import main

        main._reset_model_queue()
        try:
            self.assertTrue(main._enqueue(main._Ticket(100, main.CancelToken())))
            for _ in range(main._QUEUE_LIMIT):
                self.assertTrue(main._enqueue(main._Ticket(100, main.CancelToken())))
            response = TestClient(main.app).post(
                "/api/rewrite",
                json={"text": "Короткий текст.", "style": "simple", "request_id": "queue-full"},
            )
            self.assertEqual(response.status_code, 429)
            self.assertIn("Очередь заполнена", response.json()["detail"])
        finally:
            main._reset_model_queue()

    def test_stats_failure_still_returns_the_text(self) -> None:
        import json

        from fastapi.testclient import TestClient

        from app import main

        def fake_rewrite(text, style, terms, model, on_progress=None, **kwargs):
            return "Готово."

        def denied():
            raise PermissionError("denied")

        original_rewrite = main.rewrite_text
        original_add = main.add_rewrite
        main.rewrite_text = fake_rewrite
        main.add_rewrite = denied
        main._reset_model_queue()
        try:
            response = TestClient(main.app).post(
                "/api/rewrite",
                json={"text": "Исходный текст.", "style": "simple", "request_id": "stats-fail"},
            )
            self.assertEqual(response.status_code, 200)
            lines = [json.loads(line) for line in response.text.splitlines() if line.strip()]
            result = next(item for item in lines if item["type"] == "result")
            self.assertEqual(result["result"], "Готово.")
        finally:
            main.rewrite_text = original_rewrite
            main.add_rewrite = original_add
            main._reset_model_queue()

    def test_unexpected_failure_names_the_reason(self) -> None:
        import json

        from fastapi.testclient import TestClient

        from app import main

        def broken(text, style, terms, model, on_progress=None, **kwargs):
            raise RuntimeError("сломанный кусок")

        original_rewrite = main.rewrite_text
        main.rewrite_text = broken
        main._reset_model_queue()
        try:
            response = TestClient(main.app).post(
                "/api/rewrite",
                json={"text": "Исходный текст.", "style": "simple", "request_id": "broken-job"},
            )
            lines = [json.loads(line) for line in response.text.splitlines() if line.strip()]
            detail = next(item["detail"] for item in lines if item["type"] == "error")
            self.assertIn("сломанный кусок", detail)
        finally:
            main.rewrite_text = original_rewrite
            main._reset_model_queue()

    def test_lone_surrogate_does_not_break_the_request(self) -> None:
        from app.main import RewriteRequest

        payload = RewriteRequest(text="Привет \ud800", style="simple")
        payload.text.encode("utf-8")


class StoreTests(unittest.TestCase):
    def test_corrupt_stats_are_not_overwritten(self) -> None:
        import tempfile
        from pathlib import Path

        import app.stats as stats
        from app.store import StoreError

        original_dir = stats.DATA_DIR
        original_file = stats.STATS_FILE
        try:
            with tempfile.TemporaryDirectory() as folder:
                folder_path = Path(folder)
                stats.DATA_DIR = folder_path
                stats.STATS_FILE = folder_path / "stats.json"
                stats.STATS_FILE.write_text("{", encoding="utf-8")
                self.assertEqual(stats.load_stats(), {"rewrites": 0, "likes": 0})
                with self.assertRaises(StoreError):
                    stats.add_rewrite()
                self.assertEqual(stats.STATS_FILE.read_text(encoding="utf-8"), "{")
                self.assertTrue(Path(str(stats.STATS_FILE) + ".bak").is_file())
        finally:
            stats.DATA_DIR = original_dir
            stats.STATS_FILE = original_file

    def test_corrupt_ideas_are_not_overwritten(self) -> None:
        import tempfile
        from pathlib import Path

        import app.feedback as feedback
        from app.store import StoreError

        original_dir = feedback.DATA_DIR
        original_file = feedback.FEEDBACK_FILE
        try:
            with tempfile.TemporaryDirectory() as folder:
                folder_path = Path(folder)
                feedback.DATA_DIR = folder_path
                feedback.FEEDBACK_FILE = folder_path / "feedback.json"
                feedback.FEEDBACK_FILE.write_text("{", encoding="utf-8")
                self.assertEqual(feedback.load_ideas(), [])
                with self.assertRaises(StoreError):
                    feedback.add_idea("", "Новая идея")
                self.assertEqual(feedback.FEEDBACK_FILE.read_text(encoding="utf-8"), "{")
                self.assertTrue(Path(str(feedback.FEEDBACK_FILE) + ".bak").is_file())
        finally:
            feedback.DATA_DIR = original_dir
            feedback.FEEDBACK_FILE = original_file

    def test_corrupt_terms_are_not_overwritten(self) -> None:
        import tempfile
        from pathlib import Path

        import app.terms as terms
        from app.store import StoreError

        original_file = terms.TERMS_FILE
        original_dir = terms.DATA_DIR
        original_cache = (terms._cache_token, list(terms._cache_terms))
        try:
            with tempfile.TemporaryDirectory() as folder:
                folder_path = Path(folder)
                terms.DATA_DIR = folder_path
                terms.TERMS_FILE = folder_path / "terms.json"
                terms.TERMS_FILE.write_text("{", encoding="utf-8")
                terms._cache_token = None
                self.assertEqual(terms.load_terms(), [])
                with self.assertRaises(StoreError):
                    terms.add_term("новый термин")
                self.assertEqual(terms.TERMS_FILE.read_text(encoding="utf-8"), "{")
                self.assertTrue(Path(str(terms.TERMS_FILE) + ".bak").is_file())
        finally:
            terms.DATA_DIR = original_dir
            terms.TERMS_FILE = original_file
            terms._cache_token, terms._cache_terms = original_cache


class EditorTableTests(unittest.TestCase):
    def test_word_indent_is_not_a_table(self) -> None:
        import subprocess
        from pathlib import Path

        root = Path(__file__).resolve().parents[1]
        script = r"""
const fs = require("fs");
const vm = require("vm");
const src = fs.readFileSync(process.argv[1], "utf8");
const start = src.indexOf("function parseDocument");
const end = src.indexOf("function prepareIncoming");
if (start < 0 || end < 0) process.exit(2);
const ctx = {};
vm.runInNewContext(src.slice(start, end), ctx);
const text = [
  "До таблицы.",
  "\tВыручка начала ускоряться.",
  "\t Во втором квартале давление было ощутимым.",
  "§§TABLE",
  "Год\t2026\t2027",
  "Выручка\t111\t121",
  "ЧП\t12\t14",
  "§§ENDTABLE",
  "После таблицы.",
].join("\n");
const out = ctx.promoteTabTables(text);
if (out.split("§§TABLE").length - 1 !== 1) process.exit(3);
if (!out.includes("Выручка начала ускоряться")) process.exit(4);
const tsv = ctx.promoteTabTables("Показатель\t2023\t2024\nВыручка\t1,31\t1,45");
if (!tsv.startsWith("§§TABLE") || !tsv.includes("1,31")) process.exit(5);
"""
        result = subprocess.run(
            ["node", "-e", script, str(root / "static" / "source-editor.js")],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)


class RemovedCommaTests(unittest.TestCase):
    def test_deleted_comma_is_marked_as_punctuation(self) -> None:
        from app.highlight import highlight_proofread

        source = "Он сказал, что придёт."
        result = "Он сказал что придёт."
        segments = highlight_proofread(source, result)
        self.assertEqual("".join(segment["text"] or "" for segment in segments), result)
        marked = "".join(segment["text"] or "" for segment in segments if segment["kind"] == "punctuation")
        self.assertTrue(marked.isspace())
        self.assertNotIn("л", marked)
        self.assertNotIn(",", "".join(segment["text"] or "" for segment in segments))

    def test_deleted_comma_is_marked_in_grammar_mode(self) -> None:
        from app.highlight import highlight_proofread

        segments = highlight_proofread("Документ, готов.", "Документ готов.", grammar=True)
        marked = "".join(segment["text"] or "" for segment in segments if segment["kind"] == "punctuation")
        self.assertTrue(marked.isspace())
        self.assertNotIn("т", marked)

    def test_kept_comma_is_not_marked(self) -> None:
        from app.highlight import highlight_proofread

        text = "Он сказал, что придёт."
        segments = highlight_proofread(text, text)
        self.assertFalse(any(segment["kind"] for segment in segments))

    def test_added_comma_stays_punctuation(self) -> None:
        from app.highlight import highlight_proofread

        segments = highlight_proofread("Он сказал что придёт.", "Он сказал, что придёт.")
        marked = "".join(segment["text"] or "" for segment in segments if segment["kind"] == "punctuation")
        self.assertIn(",", marked)


def setUpModule() -> None:
    import os

    os.environ["MONITOR"] = "0"


class MonitorTests(unittest.TestCase):
    def setUp(self) -> None:
        import os
        import tempfile
        from pathlib import Path

        import app.monitor as monitor

        self.saved = {key: os.environ.get(key) for key in ("MONITOR", "MONITOR_FILE", "MODEL_ADMIN_KEY")}
        self.folder = tempfile.TemporaryDirectory()
        os.environ["MONITOR"] = "1"
        os.environ["MONITOR_FILE"] = str(Path(self.folder.name) / "monitor.jsonl")
        os.environ["MODEL_ADMIN_KEY"] = "local-admin"
        monitor._visits.clear()
        monitor._probe = None
        monitor._store_problem_at = 0.0
        self.monitor = monitor

    def tearDown(self) -> None:
        import os

        for key, value in self.saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.folder.cleanup()

    def test_names_from_a_netbios_answer(self) -> None:
        import struct

        import app.identity as identity

        def record(label: str, suffix: int, group: bool = False) -> bytes:
            raw = label.encode("latin1").ljust(15)[:15] + bytes([suffix])
            flags = 0x8000 if group else 0x0400
            return raw + struct.pack(">H", flags)

        encoded = identity._encode_netbios_name("*", 0)
        question = bytes([32]) + encoded + bytes([0]) + struct.pack(">HH", 0x0021, 0x0001)
        body = bytes([3]) + record("OFFICE", 0, group=True) + record("OFFICE-PC", 0) + record("IVANOVA", 3)
        answer = bytes([0xC0, 0x0C]) + struct.pack(">HHIH", 0x0021, 0x0001, 0, len(body)) + body
        header = struct.pack(">HHHHHH", 1, 0x8400, 1, 1, 0, 0)
        computer, user = identity.parse_netbios(header + question + answer)
        self.assertEqual(computer, "OFFICE-PC")
        self.assertEqual(user, "IVANOVA")

    def test_private_addresses_are_the_local_network(self) -> None:
        import socket

        import app.identity as identity

        self.assertTrue(identity.is_private("10.1.1.5"))
        self.assertTrue(identity.is_private("172.16.0.4"))
        self.assertTrue(identity.is_private("192.168.1.20"))
        self.assertFalse(identity.is_private("172.32.0.4"))
        self.assertFalse(identity.is_private("8.8.8.8"))
        self.assertTrue(identity.is_loopback("127.0.0.1"))
        self.assertEqual(identity._ignore_ourselves(socket.gethostname(), "someone"), ("", ""))
        self.assertEqual(identity._ignore_ourselves("OTHER-PC", "PETROV"), ("OTHER-PC", "PETROV"))

    def test_this_computer_is_named_without_a_network_query(self) -> None:
        import getpass
        import socket

        import app.identity as identity

        computer, user = identity.describe("127.0.0.1")
        self.assertEqual(computer, socket.gethostname())
        self.assertEqual(user, getpass.getuser())

    def test_counts_people_and_seconds_per_thousand_characters(self) -> None:
        import json
        from pathlib import Path

        self.monitor.record_visit("", "b11111111")
        self.monitor.record_visit("", "b11111111")
        self.monitor.record_visit("", "b22222222")
        self.monitor.record_job(
            ip="",
            browser="b11111111",
            mode="rewrite",
            model="t-lite",
            chars=2000,
            queue_ms=300,
            model_ms=4000,
            first_ms=800,
            ok=True,
            kind="ok",
        )
        self.monitor.record_job(
            ip="",
            browser="b22222222",
            mode="proofread",
            model="t-lite",
            chars=1000,
            queue_ms=0,
            model_ms=None,
            first_ms=None,
            ok=False,
            kind="connect",
            error="Не удалось подключиться",
        )
        report = self.monitor.summary({"running": 0, "waiting": 0, "limit": 8})
        self.assertEqual(report["periods"]["day"]["visitors"], 2)
        self.assertEqual(report["periods"]["day"]["active"], 2)
        self.assertEqual(report["periods"]["day"]["requests"], 2)
        self.assertAlmostEqual(report["speed"]["rewrite"], 2.0)
        self.assertIsNone(report["speed"]["proofread"])
        self.assertEqual(report["errors"]["connect"], 1)
        saved = json.loads(Path(self.monitor.log_path()).read_text(encoding="utf-8").splitlines()[-1])
        self.assertNotIn("text", saved)
        self.assertEqual(len([line for line in Path(self.monitor.log_path()).read_text(encoding="utf-8").splitlines() if '"visit"' in line]), 2)

    def test_a_full_queue_is_reported_ahead_of_a_quiet_model(self) -> None:
        self.monitor.record_probe(False, "Нет связи с моделью")
        full = self.monitor.summary({"running": 1, "waiting": 8, "limit": 8})
        self.assertEqual(full["state"], "queue")
        self.assertEqual(full["state_label"], "Очередь заполнена")
        down = self.monitor.summary({"running": 0, "waiting": 0, "limit": 8})
        self.assertEqual(down["state"], "down")

    def test_failure_kinds(self) -> None:
        self.assertEqual(self.monitor.failure_kind("Запрос остановлен.", 499), "cancelled")
        self.assertEqual(self.monitor.failure_kind("Очередь заполнена. Попробуйте через несколько минут."), "queue_full")
        self.assertEqual(self.monitor.failure_kind("Модель не ответила вовремя.", 504), "timeout")
        self.assertEqual(self.monitor.failure_kind("Не удалось подключиться к Ollama.", 503), "connect")
        self.assertEqual(self.monitor.failure_kind("Модель вернула пустой ответ."), "empty")

    def test_learn_page_shows_the_usage_gifs(self) -> None:
        from fastapi.testclient import TestClient

        from app.main import app

        client = TestClient(app)
        page = client.get("/learn")
        self.assertEqual(page.status_code, 200)
        self.assertIn("Обучение", page.text)
        self.assertIn("/static/learn/rewrite.gif", page.text)
        self.assertIn("/static/learn/comment.gif", page.text)
        self.assertIn("/static/learn/dictionary.gif", page.text)
        home = client.get("/")
        self.assertIn('href="/learn"', home.text)
        for name in ("rewrite.gif", "comment.gif", "dictionary.gif"):
            gif = client.get(f"/static/learn/{name}")
            self.assertEqual(gif.status_code, 200)
            self.assertTrue(gif.content.startswith(b"GIF"))

    def test_monitor_page_is_closed_without_the_admin_key(self) -> None:
        from fastapi.testclient import TestClient

        from app.main import app

        self.monitor.record_probe(True, "Модель на связи, в списке 1.")
        client = TestClient(app)
        page = client.get("/monitor")
        self.assertEqual(page.status_code, 200)
        self.assertIn("Наблюдение", page.text)
        denied = client.get("/api/monitor")
        self.assertEqual(denied.status_code, 403)
        allowed = client.get("/api/monitor", headers={"X-Model-Key": "local-admin"})
        self.assertEqual(allowed.status_code, 200)
        self.assertEqual(allowed.json()["state"], "up")
        self.assertIn(allowed.json()["model"]["ok"], ("yes", "no"))
        self.assertTrue(allowed.json()["model"]["detail"])
        self.assertIn("periods", allowed.json())
        shared = client.get(
            "/api/monitor",
            headers={"Origin": "http://10.0.0.8:3000", "X-Model-Key": "local-admin"},
        )
        self.assertEqual(shared.status_code, 200)
        self.assertEqual(shared.headers.get("access-control-allow-origin"), "*")
        self.assertEqual(client.get("/api/monitor?key=local-admin").status_code, 403)
        preflight = client.options(
            "/api/monitor",
            headers={
                "Origin": "http://10.0.0.8:3000",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "X-Model-Key",
            },
        )
        self.assertEqual(preflight.status_code, 204)
        self.assertIn("x-model-key", preflight.headers.get("access-control-allow-headers", "").lower())


class NewDocxTests(unittest.TestCase):
    def test_text_becomes_a_word_file(self) -> None:
        from app.docx_text import load_blocks, text_to_docx
        from app.tables import format_table

        text = "Первый абзац.\n\n" + format_table([["Склад", "Остаток"], ["Север", "12"]]) + "\n\nПоследний абзац."
        blocks = load_blocks(text_to_docx(text))
        self.assertEqual([block.kind for block in blocks if block.text.strip()], ["p", "tbl", "p"])
        self.assertEqual(blocks[0].text, "Первый абзац.")
        self.assertIn("Север", blocks[1].text)
        self.assertEqual(blocks[-1].text, "Последний абзац.")
        with self.assertRaises(ValueError):
            text_to_docx("   ")

    def test_new_docx_is_for_the_admin(self) -> None:
        import os

        from fastapi.testclient import TestClient

        from app import main

        previous = os.environ.get("MODEL_ADMIN_KEY")
        os.environ["MODEL_ADMIN_KEY"] = "local-admin"
        try:
            client = TestClient(main.app)
            self.assertEqual(client.post("/api/docx/new", json={"text": "Абзац."}).status_code, 403)
            response = client.post("/api/docx/new", json={"text": "Абзац."}, headers={"X-Model-Key": "local-admin"})
        finally:
            if previous is None:
                os.environ.pop("MODEL_ADMIN_KEY", None)
            else:
                os.environ["MODEL_ADMIN_KEY"] = previous
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(b"PK"))


class HistoryTests(unittest.TestCase):
    OWNER = "h" + "a" * 32

    def setUp(self) -> None:
        import tempfile
        from pathlib import Path

        from app import history

        self.history = history
        self.folder = tempfile.TemporaryDirectory()
        self.original_dir = history.HISTORY_DIR
        history.HISTORY_DIR = Path(self.folder.name) / "history"

    def tearDown(self) -> None:
        self.history.HISTORY_DIR = self.original_dir
        self.folder.cleanup()

    def add(self, before: str, after: str, owner: str | None = None) -> int | None:
        return self.history.add_step(
            owner or self.OWNER,
            mode="rewrite",
            style="Простой",
            note="",
            before=before,
            after=after,
            segments=[{"text": after, "kind": None}],
        )

    def test_steps_chain_and_return(self) -> None:
        first = self.add("Исходник.", "Шаг один.")
        second = self.add("Шаг один.", "Шаг два.")
        third = self.add("Другой документ.", "Его правка.")
        steps = self.history.list_steps(self.OWNER)
        self.assertEqual([step["id"] for step in steps], [first, second, third])
        self.assertEqual([step["joined"] for step in steps], [False, True, False])
        full = self.history.get_step(self.OWNER, first)
        self.assertEqual(full["before"], "Исходник.")
        self.assertEqual(full["after"], "Шаг один.")
        self.assertIsNone(self.history.get_step("h" + "b" * 32, first))

    def test_bad_owner_is_not_stored(self) -> None:
        self.assertIsNone(self.add("а", "б", owner="../../etc"))
        self.assertEqual(self.history.owner_id("../x"), "")
        self.assertFalse(self.history.HISTORY_DIR.exists())

    def test_old_steps_disappear(self) -> None:
        import os
        import time

        self.add("Старый.", "Старый итог.")
        path = self.history.HISTORY_DIR / f"{self.OWNER}.json"
        stale = time.time() - 7 * 3600
        data = path.read_text(encoding="utf-8").replace('"at": ', '"at": 1, "was": ')
        path.write_text(data, encoding="utf-8")
        self.assertEqual(self.history.list_steps(self.OWNER), [])
        os.utime(path, (stale, stale))
        self.history.prune()
        self.assertFalse(path.exists())

    def test_zero_hours_keeps_nothing(self) -> None:
        import os

        previous = os.environ.get("HISTORY_HOURS")
        os.environ["HISTORY_HOURS"] = "0"
        try:
            self.assertIsNone(self.add("а", "б"))
        finally:
            if previous is None:
                os.environ.pop("HISTORY_HOURS", None)
            else:
                os.environ["HISTORY_HOURS"] = previous

    def test_owner_size_is_capped(self) -> None:
        original = self.history._MAX_OWNER_BYTES
        self.history._MAX_OWNER_BYTES = 4000
        try:
            for index in range(6):
                self.add(f"до {index}", "я" * 600 + str(index))
        finally:
            self.history._MAX_OWNER_BYTES = original
        steps = self.history.list_steps(self.OWNER)
        self.assertLess(len(steps), 6)
        self.assertTrue(steps[-1]["preview"].endswith("…"))

    def test_rewrite_records_a_step_for_its_owner(self) -> None:
        import json

        from fastapi.testclient import TestClient

        from app import main

        original = main.rewrite_text
        original_add = main.add_rewrite
        main.rewrite_text = lambda text, style, terms, model, on_progress=None, **kwargs: "Готово."
        main.add_rewrite = lambda: {"rewrites": 0}
        main._reset_model_queue()
        client = TestClient(main.app)
        try:
            response = client.post(
                "/api/rewrite",
                json={"text": "Исходный текст.", "style": "simple", "note": "короче", "request_id": "hist-1"},
                headers={"X-History": self.OWNER},
            )
        finally:
            main.rewrite_text = original
            main.add_rewrite = original_add
            main._reset_model_queue()
        lines = [json.loads(line) for line in response.text.splitlines() if line.strip()]
        result = next(item for item in lines if item["type"] == "result")
        self.assertIsInstance(result["step"], int)
        listed = client.get("/api/history", headers={"X-History": self.OWNER}).json()
        self.assertEqual(listed["steps"][0]["note"], "короче")
        self.assertEqual(listed["steps"][0]["style"], "Простой")
        step = client.get(f"/api/history/{result['step']}", headers={"X-History": self.OWNER}).json()
        self.assertEqual(step["before"], "Исходный текст.")
        self.assertEqual(step["after"], "Готово.")
        self.assertEqual(client.get(f"/api/history/{result['step']}").status_code, 404)
        self.assertEqual(client.delete("/api/history", headers={"X-History": self.OWNER}).status_code, 200)
        self.assertEqual(client.get("/api/history", headers={"X-History": self.OWNER}).json()["steps"], [])


if __name__ == "__main__":
    unittest.main()
