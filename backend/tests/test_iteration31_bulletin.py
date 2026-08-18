"""Iteration 31: Verify _extract_json_array bug fix + bulletin endpoints regression."""
import os
import sys
import uuid
from datetime import datetime, timezone

import pytest
import requests
from dotenv import load_dotenv

sys.path.insert(0, "/app/backend")

load_dotenv("/app/frontend/.env")
load_dotenv("/app/backend/.env")
BASE_URL = os.environ["REACT_APP_BACKEND_URL"].rstrip("/")
API = f"{BASE_URL}/api"
ADMIN_TOKEN = os.environ["TEST_GENERAL_SESSION_TOKEN"]
H_ADMIN = {"Authorization": f"Bearer {ADMIN_TOKEN}"}


# ---------- Unit tests: _extract_json_array + _parse_posts must NEVER raise ----------
class TestExtractJsonArrayUnit:
    def setup_method(self) -> None:
        from routes.bulletin import _extract_json_array, _parse_posts, _normalize_post
        self.extract = _extract_json_array
        self.parse = _parse_posts
        self.normalize = _normalize_post

    def test_valid_json_array_plain(self) -> None:
        text = '[{"title":"T","summary":"S","peptide":"BPC-157","year":2024,"source_url":"https://x","journal":"J"}]'
        arr = self.extract(text)
        assert isinstance(arr, list) and len(arr) == 1
        posts = self.parse(text)
        assert posts[0]["title"] == "T" and posts[0]["year"] == 2024

    def test_valid_json_array_in_fences(self) -> None:
        text = '```json\n[{"title":"T","summary":"S"}]\n```'
        assert len(self.extract(text)) == 1
        assert len(self.parse(text)) == 1

    def test_json_object_not_array(self) -> None:
        # regex `\[.*\]` won't match => returns []
        text = '{"title":"T","summary":"S"}'
        assert self.extract(text) == []
        assert self.parse(text) == []

    def test_truncated_invalid_json(self) -> None:
        text = '[{"title":"T","summary":"S"'
        assert self.extract(text) == []
        assert self.parse(text) == []

    def test_empty_string(self) -> None:
        assert self.extract("") == []
        assert self.parse("") == []

    def test_no_array_at_all(self) -> None:
        assert self.extract("just prose, nothing here") == []
        assert self.parse("just prose, nothing here") == []

    def test_entries_missing_title_or_summary(self) -> None:
        text = '[{"title":"OnlyT"}, {"summary":"OnlyS"}, {"title":"T","summary":"S"}]'
        posts = self.parse(text)
        assert len(posts) == 1 and posts[0]["title"] == "T"

    def test_non_dict_entries(self) -> None:
        text = '["string entry", 42, null, {"title":"T","summary":"S"}]'
        posts = self.parse(text)
        assert len(posts) == 1

    def test_year_as_string_digit(self) -> None:
        text = '[{"title":"T","summary":"S","year":"2023"}]'
        posts = self.parse(text)
        assert posts[0]["year"] == 2023

    def test_year_non_digit(self) -> None:
        text = '[{"title":"T","summary":"S","year":"recent"}]'
        posts = self.parse(text)
        assert posts[0]["year"] is None

    def test_year_missing(self) -> None:
        text = '[{"title":"T","summary":"S"}]'
        posts = self.parse(text)
        assert posts[0]["year"] is None

    def test_never_raises_random_inputs(self) -> None:
        # Ensure no NameError/UnboundLocalError on any weird input
        for bad in ["", "[", "]", "[]", "[[[", "null", "[null]", "```json``` [", "[{,,,}]", "[{\"a\":1}]"]:
            assert isinstance(self.extract(bad), list)
            assert isinstance(self.parse(bad), list)


# ---------- API regression ----------
class TestBulletinPublicAPI:
    def test_public_bulletin_returns_published(self) -> None:
        r = requests.get(f"{API}/bulletin", timeout=15)
        assert r.status_code == 200
        posts = r.json()
        assert isinstance(posts, list)
        assert len(posts) == 6, f"Expected 6 published posts, got {len(posts)}"
        for p in posts:
            assert "title" in p and "summary" in p and "source_url" in p
        # At least some should be enriched with shop_product_id when peptide matches catalog
        enriched = [p for p in posts if p.get("shop_product_id")]
        print(f"Enriched posts: {len(enriched)}/{len(posts)}")

    def test_admin_bulletin_unauth(self) -> None:
        assert requests.get(f"{API}/admin/bulletin", timeout=10).status_code == 401
        assert requests.get(f"{API}/admin/bulletin/draft-count", timeout=10).status_code == 401

    def test_admin_bulletin_counts(self) -> None:
        r = requests.get(f"{API}/admin/bulletin", headers=H_ADMIN, timeout=15)
        assert r.status_code == 200
        data = r.json()
        assert "posts" in data and "counts" in data
        counts = data["counts"]
        assert counts.get("published") == 6, f"published={counts}"
        assert counts.get("draft") == 3, f"draft={counts}"
        assert counts.get("rejected") == 0, f"rejected={counts}"

    def test_admin_draft_count(self) -> None:
        r = requests.get(f"{API}/admin/bulletin/draft-count", headers=H_ADMIN, timeout=10)
        assert r.status_code == 200
        assert r.json().get("count") == 3


# ---------- Lifecycle test on TEMP doc ----------
class TestBulletinLifecycle:
    def test_edit_approve_reject_delete(self) -> None:
        import asyncio
        from motor.motor_asyncio import AsyncIOMotorClient

        mongo_url = os.environ.get("MONGO_URL")
        db_name = os.environ.get("DB_NAME")
        if not mongo_url or not db_name:
            for line in open("/app/backend/.env").read().splitlines():
                if line.startswith("MONGO_URL="):
                    mongo_url = line.split("=", 1)[1].strip()
                if line.startswith("DB_NAME="):
                    db_name = line.split("=", 1)[1].strip()

        post_id = str(uuid.uuid4())
        temp_doc = {
            "id": post_id,
            "title": "TEST_TEMP Bulletin Post",
            "title_lower": "test_temp bulletin post",
            "summary": "Temporary draft for lifecycle testing.",
            "journal": "TestJournal",
            "year": 2024,
            "source_url": "https://example.com/test",
            "peptide": "BPC-157",
            "status": "draft",
            "generated_by": "test",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "published_at": None,
            "approved_by": None,
        }

        async def mongo_op(fn_name, *args):
            client = AsyncIOMotorClient(mongo_url)
            try:
                coll = client[db_name].bulletin_posts
                return await getattr(coll, fn_name)(*args)
            finally:
                client.close()

        asyncio.run(mongo_op("insert_one", dict(temp_doc)))
        try:
            # PUT edit
            r = requests.put(f"{API}/admin/bulletin/{post_id}", headers=H_ADMIN, json={
                "title": "TEST_TEMP Edited Title",
                "summary": "Edited summary body.",
                "journal": "TestJournal",
                "year": 2024,
                "source_url": "https://example.com/test",
                "peptide": "BPC-157",
            }, timeout=10)
            assert r.status_code == 200, r.text
            assert r.json()["title"] == "TEST_TEMP Edited Title"

            # POST approve
            r = requests.post(f"{API}/admin/bulletin/{post_id}/approve", headers=H_ADMIN, timeout=10)
            assert r.status_code == 200 and r.json()["status"] == "published"

            pub = requests.get(f"{API}/bulletin?limit=100", timeout=10).json()
            assert any(p["id"] == post_id for p in pub), "approved post missing from public feed"

            # POST reject
            r = requests.post(f"{API}/admin/bulletin/{post_id}/reject", headers=H_ADMIN, timeout=10)
            assert r.status_code == 200 and r.json()["status"] == "rejected"

            pub = requests.get(f"{API}/bulletin?limit=100", timeout=10).json()
            assert not any(p["id"] == post_id for p in pub), "rejected post still in public feed"

            # DELETE
            r = requests.delete(f"{API}/admin/bulletin/{post_id}", headers=H_ADMIN, timeout=10)
            assert r.status_code == 200 and r.json()["deleted"]

            still = asyncio.run(mongo_op("find_one", {"id": post_id}))
            assert still is None
        finally:
            asyncio.run(mongo_op("delete_one", {"id": post_id}))
