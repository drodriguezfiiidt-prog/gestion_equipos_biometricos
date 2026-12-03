-- =====================================================================
-- 1. TABLA MARCA (1FN / 2FN / 3FN)
-- =====================================================================
CREATE TABLE marca (
    id_marca SERIAL,
    nombre_marca VARCHAR(100) NOT NULL,
    
    CONSTRAINT pk_marca PRIMARY KEY (id_marca),
    CONSTRAINT uq_nombre_marca UNIQUE (nombre_marca)
);

-- =====================================================================
-- 2. TABLA MODELO (Depende de MARCA -> Relación 1:N)
-- =====================================================================
CREATE TABLE modelo (
    id_modelo SERIAL,
    id_marca INT NOT NULL,
    nombre_modelo VARCHAR(50) NOT NULL,
    
    CONSTRAINT pk_modelo PRIMARY KEY (id_modelo),
    CONSTRAINT uq_nombre_modelo UNIQUE (nombre_modelo),
    CONSTRAINT fk_modelo_marca FOREIGN KEY (id_marca) 
        REFERENCES marca(id_marca) ON UPDATE CASCADE ON DELETE RESTRICT
);

-- =====================================================================
-- 3. TABLA LOTE (Normaliza los datos compuestos de recepción)
-- =====================================================================
CREATE TABLE lote (
    id_lote SERIAL,
    codigo_lote VARCHAR(30),            -- Ej: '2513', '10.000', '700'
    descripcion_original VARCHAR(100) NOT NULL, -- Ej: 'Lote 2513 Bio500+ Septiembre 4-9-2024'
    fecha_ingreso DATE,                 -- Fecha normalizada extraída del texto
    
    CONSTRAINT pk_lote PRIMARY KEY (id_lote),
    CONSTRAINT uq_descripcion_lote UNIQUE (descripcion_original)
);

-- =====================================================================
-- 4. TABLA EQUIPO (Consolida todas las hojas de inventario)
-- =====================================================================
CREATE TABLE equipo (
    id_equipo BIGSERIAL,
    serial_etiqueta VARCHAR(30) NOT NULL,
    imei VARCHAR(20),                   -- VARCHAR(20) evita redondeo de 15 dígitos; permite NULL
    id_modelo INT NOT NULL,
    id_lote INT NOT NULL,
    fecha_registro TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    
    CONSTRAINT pk_equipo PRIMARY KEY (id_equipo),
    CONSTRAINT uq_serial_etiqueta UNIQUE (serial_etiqueta),
    CONSTRAINT fk_equipo_modelo FOREIGN KEY (id_modelo) 
        REFERENCES modelo(id_modelo) ON UPDATE CASCADE ON DELETE RESTRICT,
    CONSTRAINT fk_equipo_lote FOREIGN KEY (id_lote) 
        REFERENCES lote(id_lote) ON UPDATE CASCADE ON DELETE RESTRICT
);

-- Índices para acelerar búsquedas tipo Dashboard y trazabilidad
CREATE INDEX idx_equipo_modelo ON equipo(id_modelo);
CREATE INDEX idx_equipo_lote ON equipo(id_lote);
CREATE INDEX idx_equipo_imei ON equipo(imei) WHERE imei IS NOT NULL;