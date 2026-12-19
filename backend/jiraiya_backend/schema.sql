-- Jiraiya story database. One file per story.
-- Model-independent: nothing here refers to a provider, model or key.

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS characters (
    id          INTEGER PRIMARY KEY,
    -- Unique among non-retired characters (index below), so a retired name can be reused.
    name        TEXT NOT NULL COLLATE NOCASE,
    role        TEXT NOT NULL DEFAULT '',
    personality TEXT NOT NULL DEFAULT '',
    importance  INTEGER NOT NULL DEFAULT 3 CHECK (importance BETWEEN 1 AND 5),
    tier        TEXT NOT NULL DEFAULT 'supporting'
                CHECK (tier IN ('main', 'supporting', 'background')),
    status      TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'absent', 'dead', 'retired')),
    named       INTEGER NOT NULL DEFAULT 1 CHECK (named IN (0, 1)),
    -- Evolving condition (mood, injuries, what they carry); personality is the stable core.
    state       TEXT NOT NULL DEFAULT ''
);

-- World notes: objects, oaths, rules and facts sent only when mentioned (or always, if pinned).
CREATE TABLE IF NOT EXISTS notes (
    id       INTEGER PRIMARY KEY,
    title    TEXT NOT NULL COLLATE NOCASE UNIQUE,
    kind     TEXT NOT NULL DEFAULT 'fact'
             CHECK (kind IN ('fact', 'object', 'promise', 'rule', 'group', 'event')),
    body     TEXT NOT NULL DEFAULT '',
    triggers TEXT NOT NULL DEFAULT '',
    pinned   INTEGER NOT NULL DEFAULT 0 CHECK (pinned IN (0, 1)),
    status   TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'archived'))
);

-- Earlier names / descriptors ("the bartender") that now point at a profile.
CREATE TABLE IF NOT EXISTS character_aliases (
    character_id INTEGER NOT NULL REFERENCES characters(id) ON DELETE CASCADE,
    alias        TEXT NOT NULL COLLATE NOCASE,
    PRIMARY KEY (character_id, alias)
);

CREATE TABLE IF NOT EXISTS environments (
    id        INTEGER PRIMARY KEY,
    name      TEXT NOT NULL COLLATE NOCASE UNIQUE,
    setting   TEXT NOT NULL DEFAULT '',
    tone      TEXT NOT NULL DEFAULT '',
    rule      TEXT NOT NULL DEFAULT '',
    parent_id INTEGER REFERENCES environments(id) ON DELETE RESTRICT,
    status    TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'retired')),
    CHECK (parent_id IS NULL OR parent_id <> id)
);

CREATE TABLE IF NOT EXISTS environment_aliases (
    environment_id INTEGER NOT NULL REFERENCES environments(id) ON DELETE CASCADE,
    alias          TEXT NOT NULL COLLATE NOCASE,
    PRIMARY KEY (environment_id, alias)
);

CREATE TABLE IF NOT EXISTS story (
    id          INTEGER PRIMARY KEY CHECK (id = 1),
    title       TEXT NOT NULL,
    premise     TEXT NOT NULL DEFAULT '',
    style       TEXT NOT NULL DEFAULT '',
    genre       TEXT NOT NULL DEFAULT '',
    tone        TEXT NOT NULL DEFAULT '',
    pov         TEXT NOT NULL DEFAULT 'third_limited'
                CHECK (pov IN ('first', 'second', 'third_limited', 'third_omniscient')),
    tense       TEXT NOT NULL DEFAULT 'past' CHECK (tense IN ('past', 'present')),
    mc_id       INTEGER REFERENCES characters(id) ON DELETE RESTRICT,
    temperature REAL CHECK (temperature IS NULL OR (temperature >= 0 AND temperature <= 2)),
    target_words INTEGER CHECK (target_words IS NULL OR target_words > 0),
    -- Optional: scenes of at least this importance stay eligible even when none of the present
    -- cast was in them (NULL = off, the BUILD.md default that requires cast overlap).
    major_min   INTEGER CHECK (major_min IS NULL OR major_min BETWEEN 3 AND 5)
);

-- Directional: Mira -> Dev is independent of Dev -> Mira.
CREATE TABLE IF NOT EXISTS relationships (
    src   INTEGER NOT NULL REFERENCES characters(id) ON DELETE CASCADE,
    dst   INTEGER NOT NULL REFERENCES characters(id) ON DELETE CASCADE,
    state TEXT NOT NULL,
    PRIMARY KEY (src, dst),
    CHECK (src <> dst)
);

CREATE TABLE IF NOT EXISTS scenes (
    id           INTEGER PRIMARY KEY,
    seq          INTEGER NOT NULL UNIQUE,
    prose        TEXT NOT NULL,
    summary      TEXT NOT NULL,
    importance   INTEGER NOT NULL CHECK (importance BETWEEN 1 AND 5),
    changes_json TEXT NOT NULL DEFAULT '[]',
    created_at   TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS scene_cast (
    scene_id     INTEGER NOT NULL REFERENCES scenes(id) ON DELETE CASCADE,
    character_id INTEGER NOT NULL REFERENCES characters(id) ON DELETE RESTRICT,
    PRIMARY KEY (scene_id, character_id)
);

-- A scene may move through several places (e.g. a chase).
CREATE TABLE IF NOT EXISTS scene_places (
    scene_id INTEGER NOT NULL REFERENCES scenes(id) ON DELETE CASCADE,
    env_id   INTEGER NOT NULL REFERENCES environments(id) ON DELETE RESTRICT,
    PRIMARY KEY (scene_id, env_id)
);

-- Audit trail of every profile change: accepted with a scene, or a direct author edit.
CREATE TABLE IF NOT EXISTS history (
    id          INTEGER PRIMARY KEY,
    scene_id    INTEGER REFERENCES scenes(id) ON DELETE SET NULL,
    kind        TEXT NOT NULL,
    change_json TEXT NOT NULL,
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Working draft. Never holds connection configuration or keys.
CREATE TABLE IF NOT EXISTS draft (
    singleton_id         INTEGER PRIMARY KEY CHECK (singleton_id = 1),
    direction            TEXT NOT NULL DEFAULT '',
    cast_json            TEXT NOT NULL DEFAULT '[]',
    env_json             TEXT NOT NULL DEFAULT '[]',
    prose                TEXT NOT NULL DEFAULT '',
    summary              TEXT NOT NULL DEFAULT '',
    importance           INTEGER NOT NULL DEFAULT 3 CHECK (importance BETWEEN 1 AND 5),
    pending_changes_json TEXT NOT NULL DEFAULT '[]'
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_characters_live_name ON characters(name COLLATE NOCASE)
    WHERE status <> 'retired';
CREATE INDEX IF NOT EXISTS idx_scene_cast_char ON scene_cast(character_id);
CREATE INDEX IF NOT EXISTS idx_scene_places_env ON scene_places(env_id);
CREATE INDEX IF NOT EXISTS idx_env_parent ON environments(parent_id);
