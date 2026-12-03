import os
import pandas as pd
import psycopg2
from psycopg2.extras import execute_values
from dotenv import load_dotenv

# ==============================================================================
# 1. CONFIGURACIÓN LOCAL (leída desde variables de entorno / archivo .env)
# ==============================================================================
load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

RUTA_EXCEL = os.getenv("RUTA_EXCEL_EQUIPOS", "")

DB_CONFIG = {
    "host": os.getenv("DB_HOST", "localhost"),
    "port": os.getenv("DB_PORT", "5432"),
    "database": os.getenv("DB_NAME", ""),
    "user": os.getenv("DB_USER", "postgres"),
    "password": os.getenv("DB_PASSWORD", ""),
}

if not RUTA_EXCEL:
    raise ValueError("Defina RUTA_EXCEL_EQUIPOS en su archivo .env antes de ejecutar este script.")
if not DB_CONFIG["database"] or not DB_CONFIG["password"]:
    raise ValueError("Defina DB_NAME y DB_PASSWORD en su archivo .env antes de ejecutar este script.")

# ==============================================================================
# 2. LEER EL EXCEL LOCAL HOJA POR HOJA Y LIMPIAR LOS DATOS
# ==============================================================================
excel = pd.ExcelFile(RUTA_EXCEL)
print("Hojas encontradas en el Excel:", excel.sheet_names)

# Omitimos la hoja 'Dashboard' y cualquier hoja auxiliar vacía
hojas_a_procesar = [
    h for h in excel.sheet_names 
    if h.strip().lower() not in ['dashboard', 'hoja 11', 'hoja11']
]

registros_consolidados = []

for hoja in hojas_a_procesar:
    print(f"Procesando hoja: {hoja}...")
    df = pd.read_excel(excel, sheet_name=hoja, dtype=str)
    
    # Si la hoja está vacía (ej. Bio600), la saltamos sin error
    if df.dropna(how='all').empty:
        print(f"  -> La hoja '{hoja}' no tiene registros todavía. Se omite.")
        continue

    df.columns = [c.strip() for c in df.columns]

    for _, row in df.iterrows():
        serial = str(row.get('Serial Etiqueta', '')).strip()
        if not serial or serial.lower() == 'nan':
            continue

        lote_raw = str(row.get('Lote', '')).strip()
        col_modelo = str(row.get('Modelo', '')).strip()
        col_marca = str(row.get('Marca', '')).strip()
        imei_raw = str(row.get('IMEI', '')).strip()

        # Corrección 1: Invertir Marca/Modelo en la hoja FUTRONIC
        if col_modelo.upper() == 'FUTRONIC':
            marca_final = 'FUTRONIC'
            modelo_final = col_marca if col_marca and col_marca.lower() != 'nan' else 'FS88H'
        else:
            marca_final = col_marca
            modelo_final = col_modelo

        # Corrección 2: Limpiar IMEI (evita notación científica o '.0')
        if not imei_raw or imei_raw.lower() == 'nan':
            imei_final = None
        else:
            try:
                imei_final = str(int(float(imei_raw)))
            except ValueError:
                imei_final = imei_raw

        # Corrección 3: Extraer el código del Lote (ej. '2513' de 'Lote 2513...')
        partes_lote = lote_raw.split()
        codigo_lote = partes_lote[1] if len(partes_lote) > 1 else None

        registros_consolidados.append({
            'serial': serial,
            'imei': imei_final,
            'marca': marca_final,
            'modelo': modelo_final,
            'lote_desc': lote_raw,
            'codigo_lote': codigo_lote
        })

df_total = pd.DataFrame(registros_consolidados)

# Evitar seriales duplicados dentro del mismo archivo (ej. el duplicado de SZZT)
duplicados_excel = df_total['serial'].duplicated().sum()
df_total = df_total.drop_duplicates(subset=['serial'], keep='first')
print(f"\n✅ Registros limpios listos: {len(df_total):,} (Duplicados internos omitidos: {duplicados_excel})")

# ==============================================================================
# 3. INSERTAR EN TUS TABLAS DE POSTGRESQL (SIN DUPLICAR EXISTENTES)
# ==============================================================================
conn = None
cur = None

try:
    conn = psycopg2.connect(**DB_CONFIG)
    cur = conn.cursor()

    # A) Catálogo MARCA
    marcas_unicas = [(m,) for m in df_total['marca'].dropna().unique()]
    execute_values(
        cur,
        "INSERT INTO marca (nombre_marca) VALUES %s ON CONFLICT (nombre_marca) DO NOTHING",
        marcas_unicas
    )
    cur.execute("SELECT nombre_marca, id_marca FROM marca")
    mapa_marcas = dict(cur.fetchall())

    # B) Catálogo MODELO
    modelos_df = df_total[['marca', 'modelo']].drop_duplicates()
    modelos_data = [(mapa_marcas[r['marca']], r['modelo']) for _, r in modelos_df.iterrows()]
    execute_values(
        cur,
        "INSERT INTO modelo (id_marca, nombre_modelo) VALUES %s ON CONFLICT (nombre_modelo) DO NOTHING",
        modelos_data
    )
    cur.execute("SELECT nombre_modelo, id_modelo FROM modelo")
    mapa_modelos = dict(cur.fetchall())

    # C) Catálogo LOTE
    lotes_df = df_total[['codigo_lote', 'lote_desc']].drop_duplicates(subset=['lote_desc'])
    lotes_data = [(r['codigo_lote'], r['lote_desc']) for _, r in lotes_df.iterrows()]
    execute_values(
        cur,
        "INSERT INTO lote (codigo_lote, descripcion_original) VALUES %s ON CONFLICT (descripcion_original) DO NOTHING",
        lotes_data
    )
    cur.execute("SELECT descripcion_original, id_lote FROM lote")
    mapa_lotes = dict(cur.fetchall())

    # D) Tabla EQUIPO (ON CONFLICT ignora los que ya estén registrados en la BD)
    equipos_data = [
        (
            r['serial'],
            r['imei'],
            mapa_modelos[r['modelo']],
            mapa_lotes[r['lote_desc']]
        )
        for _, r in df_total.iterrows()
    ]

    sql_equipos = """
        INSERT INTO equipo (serial_etiqueta, imei, id_modelo, id_lote)
        VALUES %s
        ON CONFLICT (serial_etiqueta) DO NOTHING
    """
    execute_values(cur, sql_equipos, equipos_data, page_size=5000)

    conn.commit()
    print("🚀 ¡Proceso finalizado con éxito!")

    # Mostrar resumen actual de la base de datos
    cur.execute("""
        SELECT ma.nombre_marca, mo.nombre_modelo, COUNT(e.id_equipo)
        FROM equipo e
        JOIN modelo mo ON e.id_modelo = mo.id_modelo
        JOIN marca ma ON mo.id_marca = ma.id_marca
        GROUP BY ma.nombre_marca, mo.nombre_modelo
        ORDER BY COUNT(e.id_equipo) DESC;
    """)
    print("\n📊 Total acumulado en PostgreSQL:")
    for fila in cur.fetchall():
        print(f"  - Marca: {fila[0]} | Modelo: {fila[1]} | Equipos registrados: {fila[2]:,}")

except Exception as e:
    if conn:
        conn.rollback()
    print("❌ Error durante la ejecución:", e)
finally:
    if cur:
        cur.close()
    if conn:
        conn.close()