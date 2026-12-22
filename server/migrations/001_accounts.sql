CREATE TABLE users (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  github_id    bigint NOT NULL UNIQUE,   -- the number, not the username: usernames can be renamed and reused
  login        text   NOT NULL CHECK (length(login) <= 100),
  created_at   timestamptz NOT NULL DEFAULT now()
);

-- One row per signed-in browser or computer. Only a SHA-256 of the token is kept, so this table cannot sign anyone in.
CREATE TABLE sessions (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  user_id      bigint NOT NULL REFERENCES users ON DELETE CASCADE,
  token_hash   bytea  NOT NULL UNIQUE,
  kind         text   NOT NULL CHECK (kind IN ('web', 'cli')),
  name         text   NOT NULL CHECK (length(name) BETWEEN 1 AND 60),
  created_at   timestamptz NOT NULL DEFAULT now(),
  last_used_at timestamptz NOT NULL DEFAULT now(),
  expires_at   timestamptz NOT NULL
);
CREATE INDEX sessions_user ON sessions (user_id);

CREATE TABLE lessons (
  user_id    bigint NOT NULL REFERENCES users ON DELETE CASCADE,
  id         text   NOT NULL CHECK (id ~ '^[0-9a-f]{8}$'),
  line       text   NOT NULL CHECK (length(line) BETWEEN 1 AND 400),
  rule       text   NOT NULL CHECK (length(rule) <= 40),
  fact       jsonb,
  added      timestamptz NOT NULL,
  PRIMARY KEY (user_id, id)
);
