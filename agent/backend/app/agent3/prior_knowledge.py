"""Atomic, rebuildable SQLite FTS5 index of validated bundled engineering priors."""
from __future__ import annotations

import json
import logging
import re
import sqlite3
from pathlib import Path

from app.agent3.models import KnowledgeChunk
from app.engineering.builtin_priors import canonical, load_bundle, sha256

COLLECTION = 'engineering_priors'
BUILTIN_PROJECT = '__builtin_engineering_priors__'
NEXT_ACTION = 'Query a returned card_id for exact details. Supply operating conditions before adoption.'
NO_MATCH = 'No applicable verified value. Provide a primary document with exact table/row, units and operating conditions for review; leave the parameter unresolved.'


def install(store, root: Path | None = None) -> str:
    bundle = load_bundle(root)
    release = bundle['manifest'].release_sha256
    with store._connect() as connection:
        connection.execute('BEGIN IMMEDIATE')
        connection.execute('CREATE TABLE IF NOT EXISTS a3_prior_releases (digest TEXT PRIMARY KEY, manifest TEXT NOT NULL)')
        connection.execute('CREATE TABLE IF NOT EXISTS a3_prior_active (id INTEGER PRIMARY KEY CHECK(id=1), digest TEXT NOT NULL)')
        connection.execute('CREATE TABLE IF NOT EXISTS a3_prior_cards (release TEXT NOT NULL, card_id TEXT NOT NULL, source_id TEXT NOT NULL, card TEXT NOT NULL, source TEXT NOT NULL, PRIMARY KEY(release,card_id))')
        connection.execute('CREATE VIRTUAL TABLE IF NOT EXISTS a3_prior_fts USING fts5(release UNINDEXED, card_id UNINDEXED, text)')
        if not connection.execute('SELECT 1 FROM a3_prior_releases WHERE digest=?', (release,)).fetchone():
            for card in bundle['cards']:
                source = bundle['sources'][card.source_id]
                connection.execute('INSERT INTO a3_prior_cards VALUES (?,?,?,?,?)',
                                   (release, card.card_id, card.source_id, canonical(card.model_dump()).decode(), canonical(source.model_dump()).decode()))
                text = ' '.join([card.card_id, card.source_id, card.metric, card.definition, *card.aliases])
                connection.execute('INSERT INTO a3_prior_fts VALUES (?,?,?)', (release, card.card_id, text))
            connection.execute('INSERT INTO a3_prior_releases VALUES (?,?)',
                               (release, canonical(bundle['manifest'].model_dump()).decode()))
        connection.execute('INSERT INTO a3_prior_active VALUES (1,?) ON CONFLICT(id) DO UPDATE SET digest=excluded.digest', (release,))
    return release


def _ensure(store):
    try:
        install(store)
    except (OSError, ValueError, sqlite3.Error):
        with store._connect() as connection:
            active = connection.execute("SELECT name FROM sqlite_master WHERE name='a3_prior_active'").fetchone()
            if not active or not connection.execute('SELECT 1 FROM a3_prior_active').fetchone():
                raise
        logging.getLogger(__name__).exception('Prior release rejected; serving the complete previously validated release')


def is_builtin_id(store, source_id: str) -> bool:
    with store._connect() as connection:
        if not connection.execute("SELECT 1 FROM sqlite_master WHERE name='a3_prior_cards'").fetchone():
            return False
        return connection.execute('SELECT 1 FROM a3_prior_cards WHERE source_id=? OR card_id=? LIMIT 1', (source_id, source_id)).fetchone() is not None


def search(store, query: str, limit: int) -> list[KnowledgeChunk]:
    _ensure(store)
    query = query.strip()
    if not query:
        return []
    with store._connect() as connection:
        # All reads share one snapshot, including the active release pointer.
        connection.execute('BEGIN')
        release = connection.execute('SELECT digest FROM a3_prior_active WHERE id=1').fetchone()['digest']
        rows = connection.execute('SELECT * FROM a3_prior_cards WHERE release=? AND (card_id=? OR source_id=?) ORDER BY card_id LIMIT ?',
                                  (release, query, query, limit)).fetchall()
        if not rows:
            terms = re.findall(r'[\w.\-]+', query)
            match = ' OR '.join('"' + term.replace('"', '""') + '"' for term in terms)
            if not match:
                return []
            # The trusted release restriction precedes Top-K. User chunks never enter this ranking.
            rows = connection.execute('SELECT c.* FROM a3_prior_fts f JOIN a3_prior_cards c ON c.release=f.release AND c.card_id=f.card_id WHERE a3_prior_fts MATCH ? AND f.release=? ORDER BY bm25(a3_prior_fts), c.card_id LIMIT ?',
                                      (match, release, limit)).fetchall()
        out = []
        for row in rows:
            card, source = json.loads(row['card']), json.loads(row['source'])
            expected = card['card_sha256']
            if sha256(canonical({k: v for k, v in card.items() if k != 'card_sha256'})) != expected:
                raise ValueError('Stored prior card SHA-256 mismatch')
            metadata = {**card, 'source': source, 'trust_level': 'builtin_verified', 'release_sha256': release}
            metadata['applicability_status'] = applicability_status(card, query)
            out.append(KnowledgeChunk(id=card['card_id'], project_id=BUILTIN_PROJECT,
                                      source_id=card['source_id'], source_path=source['location'],
                                      page=card['locator']['pdf_page'], heading=card['metric'],
                                      text=card['definition'], metadata=metadata))
        return out


def applicability_status(card: dict, query: str) -> str:
    text = query.lower()
    if card['object_level'] == 'open_prop_static' and any(term in text for term in ('cruise', 'duct', '巡航', '涵道')):
        return 'out_of_domain'
    if card['object_level'] == 'cell' and any(term in text for term in ('pack energy density', '整包比能', '整包质量')):
        return 'conditions_missing'
    if card['object_level'] == 'aircraft_class' and any(term in text for term in ('tailless', '无尾')):
        return 'out_of_domain'
    return 'conditions_required'


def lookup_verified(store, card_id: str) -> dict | None:
    """Adoption requires an exact trusted ID; lexical near matches cannot authorize it."""
    from app.engineering.builtin_priors import Prior, Source

    rows = search(store, card_id, 1)
    if not rows or rows[0].id != card_id:
        return None
    metadata = rows[0].metadata
    source = Source.model_validate(metadata['source'])
    if source.status != 'verified_primary' or metadata.get('trust_level') != 'builtin_verified':
        return None
    Prior.model_validate({name: metadata[name] for name in Prior.model_fields})
    return metadata
