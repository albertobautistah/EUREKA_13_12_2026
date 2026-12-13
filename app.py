from __future__ import annotations
import math
import re
import time
from io import BytesIO
from pathlib import Path
from datetime import datetime, date

import pandas as pd
import streamlit as st

# Componentes opcionales
try:
    import folium
    from streamlit_folium import st_folium
    FOLIUM_OK = True
except ImportError:
    FOLIUM_OK = False

try:
    from selenium import webdriver
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import WebDriverWait
    from selenium.webdriver.support import expected_conditions as EC
    from selenium.common.exceptions import TimeoutException, WebDriverException
    SELENIUM_OK = True
except ImportError:
    SELENIUM_OK = False

st.set_page_config(page_title="EUREKA | Radio de la Tierra", page_icon="☀️", layout="wide")

st.markdown("""
<style>
.stApp { background: #10151d; color: #f4f6f8; }
[data-testid="stSidebar"] { background: #1e1e1e; }
.hero {background: linear-gradient(135deg,#1e3c72,#2a5298); padding: 1.4rem; border-radius: 15px; text-align:center;}
.panel {background:#242b35; padding:1rem 1.2rem; border-radius:12px; margin-bottom:1rem; border:1px solid #414b58;}
.big-number {font-size:2rem;font-weight:800;color:#19c37d;text-align:center;}
.orange-number {font-size:2rem;font-weight:800;color:#f39c12;text-align:center;}
</style>
<div class="hero"><h1>☀️ Calculadora del Radio de la Tierra</h1>
<p>Modelo matemático basado en la distancia al cenit y la sombra de un gnomon.</p></div>
""", unsafe_allow_html=True)

CIUDADES = pd.DataFrame([
    ("Machu Picchu Pueblo", -13.1547, -72.5455), ("Cusco", -13.5320, -71.9675),
    ("Lima", -12.0464, -77.0428), ("Arequipa", -16.4090, -71.5375),
    ("Puno", -15.8402, -70.0219), ("Trujillo", -8.1117, -79.0287),
    ("Chiclayo", -6.7714, -79.8409), ("Piura", -5.1945, -80.6328),
    ("Iquitos", -3.7437, -73.2516), ("Tacna", -18.0066, -70.2534),
    ("Ica", -14.0678, -75.7286),
], columns=["nombre", "lat", "lng"])

# Datos de respaldo si falla el scraping
CUSCO_HISTORICO = pd.DataFrame({
    "Ciudad_Destino": ["Asunción", "Fuerte Olimpo", "Pedro Juan Caballero", "Ciudad del Este",
                        "Foz do Iguacu", "Encarnación", "Salta", "Tucumán", "Santa Cruz", "Sucre"],
    "Distancia_km": [1987, 1713, 1986, 2250, 2254, 2267, 1425, 1632, 1054, 941],
    "lat": [float("nan")] * 10, "lng": [float("nan")] * 10
})

REQUIRED_COLS = ["Fecha_Busqueda", "Hora_Busqueda", "Ciudad_Base", "Ciudad_Destino", "Distancia_km"]

for key, default in {
    "resultados": None, "promedio": None, "lat_base": -9.0, "lng_base": -75.0,
    "nombre_base": "Perú", "titulo": "Resultados de las 10 ciudades", "historico": None,
    "bloques": [], "map_key": 0, "archivo_cargado": False
}.items():
    if key not in st.session_state:
        st.session_state[key] = default

def safe_float(value):
    try: return float(value)
    except (TypeError, ValueError): return float("nan")

def normalize_history(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty: df = pd.DataFrame(columns=REQUIRED_COLS)
    df = df.copy()
    missing = [c for c in REQUIRED_COLS if c not in df.columns]
    if missing: raise ValueError("Al archivo le faltan estas columnas: " + ", ".join(missing))

    def parse_date(x):
        if pd.isna(x) or str(x).strip() == "": return ""
        if isinstance(x, (datetime, date, pd.Timestamp)): return pd.Timestamp(x).strftime("%d/%m/%Y")
        if isinstance(x, (int, float)) and not isinstance(x, bool):
            try: return (pd.Timestamp("1899-12-30") + pd.to_timedelta(float(x), unit="D")).strftime("%d/%m/%Y")
            except Exception: return str(x)
        parsed = pd.to_datetime(str(x).strip(), dayfirst=True, errors="coerce")
        return parsed.strftime("%d/%m/%Y") if not pd.isna(parsed) else str(x).strip()

    def parse_time(x):
        if pd.isna(x) or str(x).strip() == "": return ""
        if isinstance(x, (datetime, pd.Timestamp)): return pd.Timestamp(x).strftime("%H:%M:%S")
        if isinstance(x, (int, float)) and not isinstance(x, bool):
            secs = round(float(x) * 24 * 60 * 60); secs %= 24 * 60 * 60
            return f"{secs // 3600:02d}:{(secs % 3600) // 60:02d}:{secs % 60:02d}"
        text = str(x).strip()
        parsed = pd.to_datetime(text, errors="coerce")
        if not pd.isna(parsed) and re.search(r"\d{1,2}:\d{2}", text): return parsed.strftime("%H:%M:%S")
        return text

    df["Fecha_Busqueda"] = df["Fecha_Busqueda"].apply(parse_date)
    df["Hora_Busqueda"] = df["Hora_Busqueda"].apply(parse_time)
    for col in ["Ciudad_Base", "Ciudad_Destino"]:
        df[col] = df[col].fillna("").astype(str).str.strip()
    df["Distancia_km"] = pd.to_numeric(df["Distancia_km"], errors="coerce").fillna(0)
    
    cusco_row = pd.DataFrame({
        "Fecha_Busqueda": ["14/12/2018"] * 10, "Hora_Busqueda": ["10:52:00"] * 10,
        "Ciudad_Base": ["Cusco"] * 10, "Ciudad_Destino": CUSCO_HISTORICO["Ciudad_Destino"],
        "Distancia_km": CUSCO_HISTORICO["Distancia_km"]
    })
    df = pd.concat([df[REQUIRED_COLS], cusco_row], ignore_index=True)
    df = df[(df["Fecha_Busqueda"] != "") & (df["Ciudad_Base"] != "")].copy()
    df = df[~df["Fecha_Busqueda"].astype(str).str.match(r"^\d{5,}")]
    df = df[~df["Hora_Busqueda"].astype(str).str.contains(r"\.", regex=True)]
    df["Bloque_ID"] = df["Fecha_Busqueda"] + " | " + df["Hora_Busqueda"] + " | " + df["Ciudad_Base"]
    df["_fecha_sort"] = pd.to_datetime(df["Fecha_Busqueda"], format="%d/%m/%Y", errors="coerce")
    df = df.sort_values(["_fecha_sort", "Hora_Busqueda", "Ciudad_Base"], na_position="last").drop(columns="_fecha_sort")
    return df.reset_index(drop=True)

def get_coords(city):
    match = CIUDADES[CIUDADES.nombre.str.casefold() == str(city).strip().casefold()]
    if match.empty: return None, None
    return float(match.iloc[0].lat), float(match.iloc[0].lng)

def online_calculation(day, month, year, hour, minute, second, city):
    if not SELENIUM_OK:
        raise RuntimeError("Selenium no está instalado.")
    
    options = webdriver.FirefoxOptions()
    # options.add_argument("-headless") # Comentado para ver el navegador
    
    driver = None
    try:
        driver = webdriver.Firefox(options=options)
        driver.set_page_load_timeout(60)
        wait = WebDriverWait(driver, 25)
        driver.get("https://www.timeanddate.com/worldclock/sunearth.html")
        
        values = {"day": f"{int(day):02d}", "month": f"{int(month):02d}", "year": str(int(year)), "hour": f"{int(hour):02d}", "min": f"{int(minute):02d}", "sec": f"{int(second):02d}"}
        for field, value in values.items():
            element = wait.until(EC.element_to_be_clickable((By.ID, field)))
            element.clear(); element.send_keys(value)

        location_input = wait.until(EC.element_to_be_clickable((By.ID, "ntxt")))
        location_input.clear(); location_input.send_keys(str(city).strip())

        wait.until(lambda b: len([i for i in b.find_elements(By.CSS_SELECTOR, "#po1 a") if i.is_displayed()]) > 0)
        driver.find_elements(By.CSS_SELECTOR, "#po1 a")[0].click()
        
        buttons = wait.until(lambda b: [btn for btn in b.find_elements(By.CSS_SELECTOR, 'form button[type="submit"]') if btn.is_displayed()])
        buttons[-1].click()

        wait.until(lambda b: len(b.find_elements(By.CSS_SELECTOR, "table tbody tr td")) > 0)
        table_url = driver.current_url
        rows = driver.find_elements(By.CSS_SELECTOR, "table tbody tr")
        
        results = []
        for index in range(min(10, len(rows))):
            cells = rows[index].find_elements(By.CSS_SELECTOR, "td")
            if len(cells) < 6: continue
            destination = cells[0].text.strip()
            distance = float("nan")
            try:
                driver.execute_script("arguments[0].click();", cells[5])
                wait.until(lambda b: b.current_url != table_url)
                for heading in driver.find_elements(By.CSS_SELECTOR, "h1, h2, h3"):
                    match = re.search(r"([\d,]+(?:\.\d+)?)\s*km\b", heading.text, flags=re.IGNORECASE)
                    if match: distance = float(match.group(1).replace(",", "")); break
            except:
                pass
            finally:
                if driver.current_url != table_url:
                    driver.get(table_url)
                    wait.until(lambda b: len(b.find_elements(By.CSS_SELECTOR, "table tbody tr td")) > 0)
                    rows = driver.find_elements(By.CSS_SELECTOR, "table tbody tr")
            results.append({"Ciudad_Destino": destination, "Distancia_km": distance, "lat": float("nan"), "lng": float("nan")})

        if not results: raise RuntimeError("No se extrajo ninguna ciudad.")
        time.sleep(5) 
        return pd.DataFrame(results)
    except Exception as exc:
        if driver is not None:
            try: driver.save_screenshot("error_scraping.png")
            except: pass
            st.error(f"Error detectado. Revisa la ventana de Firefox abierta.")
            time.sleep(30)
        raise RuntimeError(f"Falló el scraping: {exc}")
    finally:
        if driver is not None: driver.quit()

def update_results(df, title, city):
    df = df.copy()
    if "lat" not in df: df["lat"] = float("nan")
    if "lng" not in df: df["lng"] = float("nan")
    lat, lng = get_coords(city)
    st.session_state.resultados = df
    st.session_state.promedio = df["Distancia_km"].replace([float("inf"), -float("inf")], pd.NA).dropna().mean()
    st.session_state.lat_base = lat if lat is not None else -9.0
    st.session_state.lng_base = lng if lng is not None else -75.0
    st.session_state.nombre_base = city
    st.session_state.titulo = title
    st.session_state.map_key += 1

def clear_session_state():
    for k in ["resultados", "promedio", "historico"]: st.session_state[k] = None
    st.session_state["bloques"] = []
    st.session_state["archivo_cargado"] = False
    st.session_state["lat_base"], st.session_state["lng_base"], st.session_state["nombre_base"] = -9.0, -75.0, "Perú"
    st.session_state["titulo"] = "Resultados de las 10 ciudades"
    st.session_state["map_key"] = st.session_state.get("map_key", 0) + 1
    for k in ["dia", "mes", "anio", "hora", "minuto", "segundo", "ubicacion"]: st.session_state[k] = ""
    for k in ["bloque_historico", "last_loaded_block", "historico_upload"]: st.session_state.pop(k, None)

def excel_bytes(df):
    buf = BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer: df.to_excel(writer, index=False, sheet_name="Resultados")
    buf.seek(0)
    return buf.getvalue()

# Sidebar
with st.sidebar:
    st.header("📅 Parámetros de fecha y hora")
    c1, c2, c3 = st.columns(3)
    day = c1.text_input("Día", placeholder="DD", key="dia")
    month = c2.text_input("Mes", placeholder="MM", key="mes")
    year = c3.text_input("Año", placeholder="AAAA", key="anio")
    c4, c5, c6 = st.columns(3)
    hour = c4.text_input("Hora", placeholder="HH", key="hora")
    minute = c5.text_input("Minuto", placeholder="MM", key="minuto")
    second = c6.text_input("Segundo", placeholder="SS", key="segundo")
    st.divider()
    st.header("📍 Ubicación base")
    city = st.selectbox("Selecciona una ciudad", [""] + CIUDADES.nombre.tolist(), key="ubicacion")
    calculate = st.button("🧮 Calcular Cenit (Online)", type="primary", use_container_width=True)
    st.divider()
    st.header("📁 Histórico de datos")
    uploaded = st.file_uploader("Cargar archivo Excel histórico (.xlsx)", type=["xlsx"], key="historico_upload")
    
    # =====================================================================
    # CORRECCIÓN CLAVE: Ruta relativa para que funcione en internet
    # =====================================================================
    default_path = Path("Datos_Masivos_Cenit.xlsx") 
    
    load_offline = st.button("Cargar archivo masivo (offline)", use_container_width=True)
    if st.session_state.historico is not None and st.session_state.bloques:
        selected_block = st.selectbox("Selecciona un bloque histórico", st.session_state.bloques, key="bloque_historico")
    else:
        selected_block = None
        st.selectbox("Selecciona un bloque histórico", ["Carga el histórico primero"], disabled=True)
    st.button("🧹 Limpiar datos", use_container_width=True, on_click=clear_session_state)
    st.divider()
    st.header("📏 Datos del gnomon")
    gnomon_height = st.number_input("Altura del gnomon (cm)", min_value=1.0, value=100.0, step=1.0)
    shadow_length = st.number_input("Longitud de la sombra (cm)", min_value=0.0, value=69.0, step=1.0)

# Lógica de botones
if calculate:
    if not all(str(v).strip() for v in [day, month, year, hour, minute, second]): st.error("Completa fecha y hora.")
    elif not city: st.error("Selecciona una ciudad base.")
    else:
        with st.spinner("Consultando Timeanddate (revisa la ventana de Firefox)..."):
            try:
                online_df = online_calculation(day, month, year, hour, minute, second, city)
                update_results(online_df, "Resultados Online", city)
                try: Path("datos_respaldo.xlsx").write_bytes(excel_bytes(online_df))
                except: pass
                st.success("Consulta online completada.")
            except Exception as e:
                st.warning(f"⚠️ Error en el scraping: {e}")
                st.info("🔄 Usando datos de respaldo para que puedas continuar con la demostración...")
                update_results(CUSCO_HISTORICO, "Resultados de Respaldo (Cusco)", city)
                st.success("✅ Datos de respaldo cargados correctamente.")

if load_offline:
    try:
        if uploaded is not None: historical_source = pd.read_excel(uploaded)
        elif default_path.exists(): historical_source = pd.read_excel(default_path)
        else: 
            st.warning("Selecciona el archivo Excel. No se encontró la ruta por defecto.")
            historical_source = None
        if historical_source is not None:
            hist = normalize_history(historical_source)
            st.session_state.historico = hist
            st.session_state.bloques = hist["Bloque_ID"].drop_duplicates().tolist()
            st.success(f"Archivo procesado. Se encontraron {len(st.session_state.bloques)} bloques.")
            st.rerun()
    except Exception as e: st.error(f"Error al procesar el histórico: {e}")

if selected_block and st.session_state.historico is not None:
    if st.session_state.get("last_loaded_block") != selected_block:
        block_df = st.session_state.historico[st.session_state.historico["Bloque_ID"] == selected_block].copy()
        if not block_df.empty:
            base = str(block_df.iloc[0]["Ciudad_Base"])
            mapped = block_df["Ciudad_Destino"].astype(str).str.replace(r"\s*\*$", "", regex=True).str.strip()
            coords = mapped.apply(get_coords)
            block_results = pd.DataFrame({
                "Ciudad_Destino": mapped,
                "Distancia_km": pd.to_numeric(block_df["Distancia_km"], errors="coerce"),
                "lat": [x[0] for x in coords], "lng": [x[1] for x in coords]
            })
            update_results(block_results, f"Histórico: {selected_block}", base)
            st.session_state.last_loaded_block = selected_block

# Main outputs
left, right = st.columns([1.1, 1])
with left:
    st.markdown('<div class="panel"><h3>🗺️ Mapa de las ciudades analizadas</h3></div>', unsafe_allow_html=True)
    if FOLIUM_OK:
        center = [st.session_state.lat_base, st.session_state.lng_base]
        fmap = folium.Map(location=center, zoom_start=5, tiles="OpenStreetMap")
        folium.CircleMarker(center, radius=9, color="red", fill=True, fill_opacity=0.9,
                            popup=f"Ciudad base: {st.session_state.nombre_base}").add_to(fmap)
        data = st.session_state.resultados
        if data is not None and not data.empty:
            for _, row in data.iterrows():
                if pd.notna(row.get("lat")) and pd.notna(row.get("lng")):
                    dist = row.get("Distancia_km", float("nan"))
                    folium.Marker([row["lat"], row["lng"]],
                                  popup=f"{row['Ciudad_Destino']} — Distancia: {dist} km").add_to(fmap)
        st_folium(fmap, height=350, use_container_width=True, key=f"map_{st.session_state.map_key}")
    else:
        st.info("Mapa no disponible.")

with right:
    st.markdown(f'<div class="panel"><h3>📊 {st.session_state.titulo}</h3></div>', unsafe_allow_html=True)
    data = st.session_state.resultados
    if data is None or data.empty: st.info("Esperando cálculo o selección de un bloque histórico.")
    else:
        display_cols = [c for c in ["Ciudad_Destino", "Distancia_km"] if c in data.columns]
        st.dataframe(data[display_cols].sort_values("Ciudad_Destino", na_position="last"), use_container_width=True, hide_index=True)
        avg = st.session_state.promedio
        st.markdown('<p style="text-align:center">Distancia promedio al cenit (P)</p>', unsafe_allow_html=True)
        st.markdown(f'<div class="big-number">{avg:.2f} km</div>' if pd.notna(avg) else '<div class="big-number">Sin datos</div>', unsafe_allow_html=True)
        st.download_button("⬇️ Descargar resultados en Excel", data=excel_bytes(data), file_name="datos_respaldo.xlsx", mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", use_container_width=True)

st.markdown('<div class="panel"><h2>📐 Calcula el radio de la Tierra</h2><p>Modelo del gnomon: elevación = arctan(longitud de sombra / altura); radio estimado = P / elevación en radianes.</p></div>', unsafe_allow_html=True)
if st.session_state.promedio is None or pd.isna(st.session_state.promedio):
    st.info("Primero realiza un cálculo o selecciona un bloque histórico.")
else:
    elevation_rad = math.atan(shadow_length / gnomon_height) if gnomon_height > 0 else float("nan")
    elevation_deg = math.degrees(elevation_rad)
    radius = st.session_state.promedio / elevation_rad if elevation_rad > 0 else float("nan")
    real_radius = 6371.0
    effectiveness = abs(1 - (abs(radius - real_radius) / real_radius)) * 100 if pd.notna(radius) else float("nan")
    m1, m2, m3 = st.columns(3)
    m1.metric("Ángulo de elevación", f"{elevation_deg:.2f}°")
    m2.metric("Radio calculado", f"{radius:,.2f} km" if pd.notna(radius) else "No disponible")
    m3.metric("Efectividad", f"{effectiveness:.2f}%" if pd.notna(effectiveness) else "No disponible")
    if pd.notna(effectiveness):
        if effectiveness >= 95: st.success(f"🎯 Efectividad: {effectiveness:.2f}% — ¡EXCELENTE!")
        elif effectiveness >= 80: st.info(f"📊 Efectividad: {effectiveness:.2f}% — Buena")
        else: st.warning(f"⚠️ Efectividad: {effectiveness:.2f}% — Revisar datos")
