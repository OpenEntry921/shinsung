from django.core.exceptions import ImproperlyConfigured


def database_settings(url, data_dir, *, development):
    if not url:
        return {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': data_dir / 'portal.sqlite3',
            'OPTIONS': {'timeout': 30},
        }

    from psycopg import ProgrammingError
    from psycopg.conninfo import conninfo_to_dict

    invalid = 'DATABASE_URL에 유효한 PostgreSQL 연결 문자열을 설정하세요.'
    if not url.startswith(('postgresql://', 'postgres://')):
        raise ImproperlyConfigured(invalid)
    try:
        options = conninfo_to_dict(url)
    except (ProgrammingError, ValueError):
        raise ImproperlyConfigured(invalid) from None

    database = options.pop('dbname', '')
    host = options.pop('host', '')
    user = options.pop('user', '')
    password = options.pop('password', '')
    port = options.pop('port', '')
    if port and (not port.isascii() or not port.isdecimal() or len(port) > 5 or not 1 <= int(port) <= 65535):
        raise ImproperlyConfigured(invalid)
    if not (database and host and user):
        raise ImproperlyConfigured(invalid)
    if not development and options.setdefault('sslmode', 'require') not in ('require', 'verify-ca', 'verify-full'):
        raise ImproperlyConfigured('운영 PostgreSQL 연결에는 TLS가 필요합니다.')
    options.setdefault('connect_timeout', '10')

    return {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': database,
        'HOST': host,
        'USER': user,
        'PASSWORD': password,
        'PORT': port,
        'OPTIONS': options,
        # Neon transaction pooling does not retain cursors across transactions.
        'DISABLE_SERVER_SIDE_CURSORS': True,
    }
