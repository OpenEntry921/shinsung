from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

from .database import database_settings


class DatabaseSettingsTests(SimpleTestCase):
    def test_local_sqlite_default(self):
        self.assertEqual(
            database_settings('', Path('/data'), development=False)['NAME'],
            Path('/data/portal.sqlite3'),
        )

    def test_neon_tls_options_and_encoded_password(self):
        config = database_settings(
            'postgresql://test_user:fake%40password@synthetic.invalid/test_db'
            '?sslmode=require&channel_binding=require',
            Path('/data'), development=False,
        )
        self.assertEqual(config['ENGINE'], 'django.db.backends.postgresql')
        self.assertEqual(config['PASSWORD'], 'fake@password')
        self.assertEqual(config['OPTIONS']['channel_binding'], 'require')
        self.assertTrue(config['DISABLE_SERVER_SIDE_CURSORS'])

    def test_invalid_url_fails_without_echoing_credentials(self):
        with self.assertRaisesMessage(ImproperlyConfigured, '유효한 PostgreSQL'):
            database_settings('postgresql://fake-secret@host:invalid/db', Path('/data'), development=False)

    def test_production_rejects_disabled_tls(self):
        with self.assertRaisesMessage(ImproperlyConfigured, 'TLS'):
            database_settings('postgres://user@host/db?sslmode=disable', Path('/data'), development=False)
