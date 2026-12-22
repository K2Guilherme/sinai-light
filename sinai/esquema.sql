CREATE TABLE IF NOT EXISTS condominios (
    id_condominio TEXT PRIMARY KEY NOT NULL,
    nome TEXT NOT NULL,
    cnpj TEXT NOT NULL DEFAULT '',
    origem TEXT NOT NULL CHECK(origem IN ('manual','superlogica')),
    ativo INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS instalacoes (
    id INTEGER PRIMARY KEY,
    id_condominio TEXT NOT NULL REFERENCES condominios,
    codigo TEXT NOT NULL,
    original TEXT NOT NULL,
    origem TEXT NOT NULL,
    UNIQUE(id_condominio,codigo)
);
CREATE TABLE IF NOT EXISTS acessos_light (
    id_condominio TEXT PRIMARY KEY NOT NULL REFERENCES condominios,
    usuario BLOB NOT NULL CHECK(typeof(usuario)='blob'),
    senha BLOB NOT NULL CHECK(typeof(senha)='blob')
);
CREATE TABLE IF NOT EXISTS vinculos_superlogica (
    id_instalacao INTEGER PRIMARY KEY REFERENCES instalacoes,
    id_condominio TEXT NOT NULL REFERENCES condominios
);
CREATE TABLE IF NOT EXISTS ultima_captura (
    id_instalacao INTEGER PRIMARY KEY REFERENCES instalacoes,
    estado TEXT NOT NULL,
    mensagem TEXT,
    instante TEXT,
    competencia TEXT,
    vencimento TEXT,
    arquivo TEXT,
    faturas_vencidas TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS historico_faturas (
    id INTEGER PRIMARY KEY,
    id_instalacao INTEGER NOT NULL REFERENCES instalacoes,
    competencia TEXT NOT NULL,
    vencimento TEXT,
    arquivo TEXT NOT NULL,
    sha256 TEXT NOT NULL CHECK(length(sha256)=64),
    instante TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS historico_uc ON historico_faturas(id_instalacao,competencia);
CREATE TABLE IF NOT EXISTS consultas_light (
    id INTEGER PRIMARY KEY,
    id_instalacao INTEGER NOT NULL REFERENCES instalacoes,
    referencia TEXT NOT NULL,
    estado TEXT NOT NULL,
    mensagem TEXT NOT NULL,
    arquivo TEXT,
    sha256 TEXT,
    instante TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS configuracoes (
    chave TEXT PRIMARY KEY NOT NULL,
    valor BLOB NOT NULL,
    CHECK(chave NOT IN ('app_token','access_token','gemini') OR typeof(valor)='blob')
);
CREATE TABLE IF NOT EXISTS avisos_condominio (
    id_condominio TEXT PRIMARY KEY NOT NULL REFERENCES condominios,
    pedir_sindico INTEGER NOT NULL DEFAULT 0,
    observacao TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS dados_light_despesa (
    id_condominio TEXT PRIMARY KEY NOT NULL REFERENCES condominios,
    cnpj TEXT NOT NULL DEFAULT '',
    cpf TEXT NOT NULL DEFAULT '',
    cep TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS despesas (
    id_condominio TEXT NOT NULL REFERENCES condominios,
    id_despesa TEXT NOT NULL,
    parcela TEXT NOT NULL,
    codigo TEXT,
    vencimento TEXT NOT NULL,
    competencia TEXT,
    paga INTEGER NOT NULL,
    anexo INTEGER CHECK(anexo IN (0,1)),
    motivo TEXT NOT NULL,
    PRIMARY KEY(id_condominio,id_despesa,parcela)
);
CREATE INDEX IF NOT EXISTS despesa_uc ON despesas(id_condominio,codigo,vencimento);
