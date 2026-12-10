from sqlalchemy.engine import make_url
from app.config import Settings


def test_postgres_password_is_encoded_as_a_value_not_url_syntax():
    settings = Settings(_env_file=None, database_url='', postgres_host='db', postgres_password='strong@:/?#% value')
    parsed = make_url(settings.db_url)
    assert parsed.host == 'db' and parsed.database == 'fieldnotes'
    assert parsed.password == 'strong@:/?#% value'
    assert parsed.drivername == 'postgresql+psycopg'


def test_explicit_database_url_takes_precedence_for_native_setup():
    settings = Settings(_env_file=None, database_url='sqlite:///explicit.db', postgres_host='db')
    assert settings.db_url == 'sqlite:///explicit.db'
