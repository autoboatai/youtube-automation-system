import os
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.testclient import TestClient
from firebase_admin import auth as firebase_auth

from app.auth import require_firebase_user, require_scheduler_identity
from app.main import app

client = TestClient(app)


class AuthTests(unittest.TestCase):
    def test_firebase_user_must_be_allowlisted_and_verified(self):
        with patch.dict(os.environ, {"ALLOWED_EMAILS": "owner@example.com"}), patch(
            "app.auth.firebase_admin.get_app", return_value=object()
        ), patch(
            "app.auth.firebase_auth.verify_id_token",
            return_value={
                "email": "other@example.com",
                "email_verified": True,
            },
        ):
            with self.assertRaises(HTTPException) as error:
                require_firebase_user("Bearer test-token")
        self.assertEqual(error.exception.status_code, 403)

    def test_firebase_user_is_accepted_when_allowlisted(self):
        claims = {"email": "owner@example.com", "email_verified": True}
        with patch.dict(os.environ, {"ALLOWED_EMAILS": " OWNER@example.com "}), patch(
            "app.auth.firebase_admin.get_app", return_value=object()
        ), patch("app.auth.firebase_auth.verify_id_token", return_value=claims):
            self.assertEqual(require_firebase_user("Bearer test-token"), claims)

    def test_invalid_firebase_token_is_rejected(self):
        with patch(
            "app.auth.firebase_admin.get_app", return_value=object()
        ), patch(
            "app.auth.firebase_auth.verify_id_token",
            side_effect=firebase_auth.InvalidIdTokenError("invalid"),
        ):
            with self.assertRaises(HTTPException) as error:
                require_firebase_user("Bearer invalid-token")
        self.assertEqual(error.exception.status_code, 401)

    def test_scheduler_token_must_match_configured_service_account(self):
        claims = {"email": "unexpected@example.com", "email_verified": True}
        environment = {
            "JOB_OIDC_AUDIENCE": "https://service.example",
            "SCHEDULER_SERVICE_ACCOUNT_EMAIL": "scheduler@example.com",
        }
        with patch.dict(os.environ, environment), patch(
            "app.auth.id_token.verify_oauth2_token", return_value=claims
        ):
            with self.assertRaises(HTTPException) as error:
                require_scheduler_identity("Bearer test-token")
        self.assertEqual(error.exception.status_code, 403)

    def test_public_trending_endpoints_require_identity(self):
        self.assertEqual(client.post("/api/trending/run", json={}).status_code, 401)
        self.assertEqual(client.get("/api/trending/latest").status_code, 401)
        self.assertEqual(client.post("/jobs/trending", json={}).status_code, 401)
        self.assertEqual(client.get("/api/channel").status_code, 401)
        self.assertEqual(client.get("/api/channel/videos").status_code, 401)
        self.assertEqual(client.get("/api/channel/analytics").status_code, 401)
        self.assertEqual(client.get("/api/channel/connect").status_code, 401)
        self.assertEqual(
            client.patch(
                "/api/channel/videos/abcdefghijk",
                json={
                    "title": "Updated",
                    "description": "",
                    "tags": [],
                    "privacy_status": "unlisted",
                },
            ).status_code,
            401,
        )
        self.assertEqual(
            client.delete("/api/channel/videos/abcdefghijk").status_code,
            401,
        )
        self.assertEqual(
            client.post(
                "/api/channel/comments/parent-id/reply",
                json={"text": "Reply"},
            ).status_code,
            401,
        )
        self.assertEqual(
            client.post(
                "/api/channel/comments/parent-id/moderation",
                json={"action": "rejected"},
            ).status_code,
            401,
        )
        callback = client.get(
            "/api/channel/oauth/callback",
            params={"state": "not-used", "error": "access_denied"},
            follow_redirects=False,
        )
        self.assertEqual(callback.status_code, 303)
        self.assertEqual(callback.headers["cache-control"], "no-store")
        self.assertEqual(callback.headers["referrer-policy"], "no-referrer")
        self.assertEqual(
            client.post(
                "/jobs/publish-video", json={"video_id": "video-id"}
            ).status_code,
            401,
        )

    def test_pwa_is_served_and_public_mode_is_separately_configurable(self):
        environment = {
            "FIREBASE_API_KEY": "web-key",
            "FIREBASE_AUTH_DOMAIN": "example.firebaseapp.com",
            "FIREBASE_PROJECT_ID": "example",
            "FIREBASE_APP_ID": "web-app",
            "AUTO_PUBLISH_ENABLED": "true",
            "PUBLIC_PUBLISH_ENABLED": "false",
        }
        with patch.dict(os.environ, environment):
            page = client.get("/")
            config = client.get("/api/config")
        self.assertEqual(page.status_code, 200)
        self.assertIn("Trending video run", page.text)
        self.assertTrue(config.json()["automation"]["automation_enabled"])
        self.assertFalse(config.json()["automation"]["public_auto_publish_enabled"])


if __name__ == "__main__":
    unittest.main()
