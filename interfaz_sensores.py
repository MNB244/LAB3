"""
ErgoWrist - Monitor HC-05 (STM32 + BNO055 + FSR)

Funciones:
  * Inicio de sesion y registro de usuarios (cuentas locales, contrasenas con hash PBKDF2).
  * Lectura de la telemetria por el puerto saliente del HC-05.
  * Solo se usa el angulo PITCH del BNO055 (flexion/extension).
  * Zonas de riesgo (verde / amarilla / naranja / roja) segun la tabla de umbrales, con
    ventanas de tiempo. La alerta es VISUAL (banner de color + mensaje), sin sonido.
  * Graficas en vivo de angulo y fuerza (N) con lineas de umbral.
  * Registro de sesion -> CSV por usuario y reporte PDF con los datos del usuario.
  * Botones hacia la ortesis: tara del FSR y activar/silenciar su vibracion.

Dependencias:  pip install pyserial matplotlib
"""
import csv
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from collections import deque
from datetime import datetime
import tkinter as tk
from tkinter import ttk, messagebox, filedialog

from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure
import serial

# ============================================================================
#  CONFIGURACION
# ============================================================================
# Puerto SALIENTE del HC-05 (Windows: Bluetooth > Mas opciones > Puertos COM).
PUERTO_COM = "COM6"
BAUD_RATE = 9600         # Windows lo ignora en Bluetooth; igual a la UART del STM32

INVERTIR_SIGNO_ANGULO = False  # True si al flexionar/extender el signo sale al reves (tambien hay casilla)

# Umbrales de la tabla de riesgo
LIMITE_ANGULO = 20.0         # grados (|angulo| mayor a esto = fuera de rango)
LIMITE_FUERZA_N = 3.0        # Newtons (mayor a esto = presion grande)

# Tiempos (s). Los marcados "propuesto" no estaban en la tabla: ajustalos.
GRACIA_NARANJA_S = 3.0           # tabla: 3 s continuos
VIBRACION_NARANJA_EXTRA_S = 3.0  # propuesto: segundos extra antes de vibrar si persiste
GRACIA_ROJA_S = 4.0              # tabla: entre 3 y 5 s continuos
AMARILLA_CONTINUO_S = 30.0       # propuesto: limite de tiempo continuo fuera de rango
AMARILLA_ACUMULADO_S = 120.0     # propuesto: margen acumulado por sesion

# FSR 402: rango de trabajo ~0.2 a 20 N. Por encima de eso de forma sostenida casi seguro
# hay un problema de cableado (por ejemplo la resistencia de 10 k sin ir a GND).
FSR_MAX_RANGO_N = 20.0
FSR_FUERA_RANGO_S = 3.0
FSR_CALIBRADO_CON_PESAS = False  # ponlo en True cuando la tabla de fsr_sensor.c use pesas reales

AVISO_FW_VIEJO = "⚠ Firmware antiguo: no llegan ADC/CAL y el FSR viene en gramos. Graba el main.c nuevo."
VENTANA_GRAFICA_S = 15.0     # segundos visibles en las graficas
BASE = os.path.dirname(os.path.abspath(__file__))
CARPETA_REGISTROS = os.path.join(BASE, "registros")      # registros/<usuario>/*.csv
ARCHIVO_CAL = os.path.join(BASE, "calibracion.json")
ARCHIVO_USUARIOS = os.path.join(BASE, "usuarios.json")

# El firmware nuevo termina cada linea con *XX (XOR de los caracteres). Con True, las lineas
# sin suma o con suma incorrecta se descartan (asi el ruido del enlace no genera falsas alarmas).
EXIGIR_CHECKSUM = True
LINEAS_SIN_SUMA_PARA_AVISAR = 15
MENSAJES_VALIDOS = ("BNO_DIAG", "BNO_OK", "BNO_PERDIDO", "TARA_OK", "SILENCIO_TOGGLE", "BT_OK", "Error")

# Zonas: (nombre corto, nombre largo, color de fondo, color de texto)
ZONAS = [
    ("Verde",    "Zona verde (seguro)",             "#2E9E5B", "white"),
    ("Amarilla", "Zona amarilla (precaución)",      "#F2C200", "#1A202C"),
    ("Naranja",  "Zona naranja (alerta moderada)",  "#F28C28", "#1A202C"),
    ("Roja",     "Zona roja (peligro)",             "#D83A3A", "white"),
]

# ============================================================================
#  LOGICA (sin interfaz)
# ============================================================================
class GestorUsuarios:
    """Cuentas locales en un JSON. La contrasena nunca se guarda: solo sal + hash PBKDF2-SHA256."""

    iteraciones = 200_000
    RE_USUARIO = re.compile(r"^[A-Za-z0-9_.-]{3,20}$")

    def __init__(self, ruta):
        self.ruta = ruta

    def _cargar(self):
        try:
            with open(self.ruta, encoding="utf-8") as f:
                datos = json.load(f)
            return datos if isinstance(datos, dict) else {}
        except (OSError, ValueError):
            return {}

    def _guardar(self, datos):
        tmp = self.ruta + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(datos, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.ruta)

    def _hash(self, password, sal, it):
        return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), sal, it).hex()

    def registrar(self, usuario, nombre, password, confirmar):
        """Devuelve (ok, mensaje)."""
        usuario, nombre = usuario.strip(), " ".join(nombre.split())
        if not (2 <= len(nombre) <= 60):
            return False, "Escribe tu nombre completo (2 a 60 caracteres)."
        if not self.RE_USUARIO.match(usuario):
            return False, "Usuario: 3 a 20 caracteres (letras, números, . _ -)."
        if len(password) < 6:
            return False, "La contraseña debe tener al menos 6 caracteres."
        if password != confirmar:
            return False, "Las contraseñas no coinciden."
        datos = self._cargar()
        if usuario.lower() in datos:
            return False, "Ese usuario ya existe. Elige otro."
        sal = secrets.token_bytes(16)
        datos[usuario.lower()] = {
            "usuario": usuario, "nombre": nombre, "sal": sal.hex(),
            "iteraciones": self.iteraciones, "hash": self._hash(password, sal, self.iteraciones),
            "creado": datetime.now().isoformat(timespec="seconds"),
        }
        try:
            self._guardar(datos)
        except OSError as e:
            return False, f"No se pudo guardar la cuenta: {e}"
        return True, "Cuenta creada."

    def autenticar(self, usuario, password):
        """Devuelve (ok, mensaje, perfil). El mensaje de error es el mismo para usuario o clave mal."""
        reg = self._cargar().get(usuario.strip().lower())
        malo = (False, "Usuario o contraseña incorrectos.", None)
        if not reg:
            return malo
        try:
            esperado = self._hash(password, bytes.fromhex(reg["sal"]), int(reg["iteraciones"]))
        except (KeyError, ValueError):
            return malo
        if not hmac.compare_digest(esperado, reg.get("hash", "")):
            return malo
        return True, "", {"usuario": reg["usuario"], "nombre": reg["nombre"]}


def parsear_trama(linea):
    """Devuelve un dict con los campos de la telemetria, o None si la linea no lo es.

    Formato: Yaw:..,Roll:..,Pitch:..,FSR:..,ADC:..,NIVEL:..,CAL:....
    Cada campo se convierte por separado: uno danado no descarta la linea.
    'cal' se deja como texto (cuatro digitos: sys, giro, acel, mag).
    """
    if not any(k in linea for k in ("Roll:", "Pitch:", "FSR:")):
        return None
    datos = {}
    for par in linea.split(","):
        if ":" not in par:
            continue
        k, v = par.split(":", 1)
        k, v = k.strip().lower(), v.strip()
        if k == "cal":
            datos[k] = v
            continue
        try:
            datos[k] = float(v)
        except ValueError:
            pass
    return datos


def verificar_checksum(linea):
    """Devuelve (valida, payload). Si no hay '*', es valida solo cuando no se exige suma."""
    if "*" not in linea:
        return (not EXIGIR_CHECKSUM), linea
    payload, _, chk = linea.rpartition("*")
    try:
        esperado = int(chk.strip(), 16)
    except ValueError:
        return False, payload
    x = 0
    for ch in payload.encode("latin-1", errors="replace"):
        x ^= ch
    return x == esperado, payload


def normalizar_angulo(a):
    """Lleva un angulo al rango (-180, 180]."""
    a = (a + 180.0) % 360.0 - 180.0
    return 180.0 if a == -180.0 else a


def valores_plausibles(d):
    return -180.0 <= d["pitch"] <= 180.0 and 0.0 <= d["fsr"] <= 100.0


class VigilanteFSR:
    """Avisa si la fuerza se queda fuera del rango del FSR 402 durante varios segundos."""

    def __init__(self):
        self.t_desde = None

    def actualizar(self, t, fuerza):
        if fuerza <= FSR_MAX_RANGO_N:
            self.t_desde = None
            return False
        if self.t_desde is None:
            self.t_desde = t
        return (t - self.t_desde) >= FSR_FUERA_RANGO_S


class MotorRiesgo:
    """Implementa la tabla de zonas con sus ventanas de tiempo.

    Verde:    angulo en rango y fuerza <= limite        -> sin alertas.
    Amarilla: angulo fuera de rango, fuerza <= limite   -> acumula tiempo; avisa al
              superar el tiempo continuo o el acumulado de la sesion.
    Naranja:  angulo en rango, fuerza > limite          -> gracia corta; luego aviso
              visual y, si persiste, vibracion.
    Roja:     angulo fuera de rango y fuerza > limite   -> gracia corta; luego aviso
              visual + vibracion.
    """

    def __init__(self):
        self.reset()

    def reset(self):
        self.zona_prev = None
        self.t_desde = 0.0
        self.t_ult = None
        self.acum_amarilla = 0.0

    def actualizar(self, t, angulo, fuerza, p):
        """Devuelve (zona 0-3, alarma_visual, alarma_haptica, segundos_en_la_zona)."""
        fuera = abs(angulo) > p["limite_angulo"]
        fuerte = fuerza > p["limite_fuerza"]
        zona = {(False, False): 0, (True, False): 1,
                (False, True): 2, (True, True): 3}[(fuera, fuerte)]

        if zona != self.zona_prev:
            self.zona_prev = zona
            self.t_desde = t

        dt = 0.0 if self.t_ult is None else min(max(t - self.t_ult, 0.0), 2.0)
        self.t_ult = t
        if zona == 1:
            self.acum_amarilla += dt

        cont = t - self.t_desde
        visual = haptica = False
        if zona == 1:
            visual = (cont >= p["amarilla_continuo"]
                      or self.acum_amarilla >= p["amarilla_acumulado"])
        elif zona == 2:
            visual = cont >= p["gracia_naranja"]
            haptica = cont >= p["gracia_naranja"] + p["vib_naranja_extra"]
        elif zona == 3:
            visual = haptica = cont >= p["gracia_roja"]
        return zona, visual, haptica, cont


def mensaje_zona(zona, alarma, cont, acum, p):
    """Texto de apoyo para el banner."""
    if alarma == 0:
        return [
            "Operación normal",
            f"Fuera del rango: acumulado {acum:.0f} s (aviso a los {p['amarilla_acumulado']:.0f} s)",
            f"Apoyo alto: {cont:.1f} s de {p['gracia_naranja']:.0f} s",
            f"Postura y apoyo críticos: {cont:.1f} s de {p['gracia_roja']:.0f} s",
        ][zona]
    return [
        "",
        f"Tiempo fuera de rango excedido: vuelve a 0-{p['limite_angulo']:.0f}°",
        "Apoyo excesivo: alivia la presión sobre el túnel carpiano",
        "¡ALERTA! Corrige la postura y alivia la carga",
    ][zona]


# Cada muestra del registro: (t_s, angulo_pitch, fuerza_N, zona 0-3, alarma 0-2)
def calcular_estadisticas(reg):
    segs = [0.0, 0.0, 0.0, 0.0]
    max_a = max_f = 0.0
    episodios = 0
    prev_alarma = 0
    for i, m in enumerate(reg):
        max_a = max(max_a, abs(m[1]))
        max_f = max(max_f, m[2])
        if i > 0:
            dt = min(max(m[0] - reg[i - 1][0], 0.0), 2.0)  # un hueco no distorsiona
            segs[reg[i - 1][3]] += dt
        if m[4] > 0 and prev_alarma == 0:
            episodios += 1
        prev_alarma = m[4]
    dur = (reg[-1][0] - reg[0][0]) if reg else 0.0
    return {"duracion": dur, "segs": segs, "max_angulo": max_a,
            "max_fuerza": max_f, "episodios": episodios, "n": len(reg)}


def guardar_csv(ruta, reg, meta=None):
    """CSV con una primera linea '# clave=valor;...' (usuario, inicio, umbrales) para rehacer el PDF."""
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    with open(ruta, "w", newline="", encoding="utf-8") as f:
        if meta:
            limpio = {k: str(v).replace(";", ",").replace("\n", " ") for k, v in meta.items()}
            f.write("# " + ";".join(f"{k}={v}" for k, v in limpio.items()) + "\n")
        w = csv.writer(f)
        w.writerow(["t_s", "pitch_deg", "fuerza_N", "zona", "alarma"])
        for m in reg:
            w.writerow([f"{m[0]:.3f}", f"{m[1]:.1f}", f"{m[2]:.2f}", ZONAS[m[3]][0], m[4]])
    return ruta


def leer_csv(ruta):
    """Devuelve (reg, meta) de un CSV guardado por guardar_csv."""
    meta, reg = {}, []
    nombres = [z[0] for z in ZONAS]
    with open(ruta, encoding="utf-8", newline="") as f:
        primera = f.readline()
        if primera.startswith("#"):
            for par in primera[1:].strip().split(";"):
                if "=" in par:
                    k, v = par.split("=", 1)
                    meta[k.strip()] = v.strip()
        else:
            f.seek(0)
        for fila in csv.DictReader(f):
            try:
                reg.append((float(fila["t_s"]), float(fila["pitch_deg"]), float(fila["fuerza_N"]),
                            nombres.index(fila["zona"]), int(fila["alarma"])))
            except (KeyError, ValueError, TypeError):
                continue
    return reg, meta


def generar_pdf(ruta, perfil, inicio, reg, p):
    """Reporte de una pagina A4: datos del usuario, resumen, tiempo por zona y graficas con umbrales."""
    est = calcular_estadisticas(reg)
    fig = Figure(figsize=(8.27, 11.69))

    fig.text(0.08, 0.955, "ErgoWrist — Reporte de sesión", fontsize=18, fontweight="bold")
    fig.text(0.08, 0.930, f"Usuario: {perfil.get('nombre', '—')} ({perfil.get('usuario', '—')})",
             fontsize=11)
    fig.text(0.08, 0.910, f"Inicio de la sesión: {inicio:%d/%m/%Y %H:%M:%S}      "
                          f"Reporte generado: {datetime.now():%d/%m/%Y %H:%M}", fontsize=9)
    fig.text(0.08, 0.892, f"Umbrales: ángulo (pitch) {p['limite_angulo']:.0f}°, "
                          f"fuerza {p['limite_fuerza']:.1f} N", fontsize=10)

    resumen = [
        f"Duración registrada: {est['duracion']:.1f} s     Muestras: {est['n']}",
        f"Ángulo máximo: {est['max_angulo']:.1f}°     Fuerza máxima: {est['max_fuerza']:.2f} N",
        f"Episodios de alarma: {est['episodios']}",
    ]
    for i, linea in enumerate(resumen):
        fig.text(0.08, 0.860 - 0.020 * i, linea, fontsize=11)

    ax_t = fig.add_axes([0.08, 0.675, 0.84, 0.14])
    ax_t.axis("off")
    filas = []
    for i, z in enumerate(ZONAS):
        pct = 100.0 * est["segs"][i] / est["duracion"] if est["duracion"] > 0 else 0.0
        filas.append([z[0], f"{est['segs'][i]:.1f} s", f"{pct:.1f} %"])
    tabla = ax_t.table(cellText=filas, colLabels=["Zona", "Tiempo", "% de la sesión"],
                       loc="center", cellLoc="center")
    tabla.auto_set_font_size(False)
    tabla.set_fontsize(10)
    tabla.scale(1, 1.5)
    for i, z in enumerate(ZONAS):
        tabla[(i + 1, 0)].set_facecolor(z[2])
        tabla[(i + 1, 0)].get_text().set_color(z[3])

    paso = max(1, len(reg) // 2000)
    sub = reg[::paso]
    t = [m[0] for m in sub]
    colores = [ZONAS[m[3]][2] for m in sub]

    ax1 = fig.add_axes([0.10, 0.37, 0.82, 0.22])
    ax1.plot(t, [m[1] for m in sub], color="#A0AEC0", linewidth=0.8)
    ax1.scatter(t, [m[1] for m in sub], c=colores, s=7, zorder=3)
    for y in (p["limite_angulo"], -p["limite_angulo"]):
        ax1.axhline(y, color="#C53030", linestyle="--", linewidth=1)
    ax1.set_title("Ángulo de flexión/extensión, pitch (°)  —  color = zona de riesgo", fontsize=10)
    ax1.set_xlabel("Tiempo (s)")
    ax1.grid(True, linestyle="--", alpha=0.4)

    ax2 = fig.add_axes([0.10, 0.07, 0.82, 0.22])
    ax2.plot(t, [m[2] for m in sub], color="#A0AEC0", linewidth=0.8)
    ax2.scatter(t, [m[2] for m in sub], c=colores, s=7, zorder=3)
    ax2.axhline(p["limite_fuerza"], color="#C53030", linestyle="--", linewidth=1)
    ax2.set_title("Fuerza de apoyo (N)", fontsize=10)
    ax2.set_xlabel("Tiempo (s)")
    ax2.grid(True, linestyle="--", alpha=0.4)

    with PdfPages(ruta) as pdf:
        pdf.savefig(fig)
    return ruta


# ============================================================================
#  ESTADO GLOBAL
# ============================================================================
gestor = GestorUsuarios(ARCHIVO_USUARIOS)
usuario_actual = None        # {"usuario": ..., "nombre": ...} tras iniciar sesion

conexion_activa = False
serial_conexion = None
buffer_datos = ""
T0 = time.monotonic()

motor = MotorRiesgo()
vig_fsr = VigilanteFSR()
alarma_activa = 0
_fase_parpadeo = False

descartadas = 0              # lineas danadas descartadas por la suma de verificacion
sin_suma_seguidas = 0
offset_pitch = 0.0           # cero de angulo (posicion neutra de la muneca)
ultimo_pitch = None

grabando = False
registro = []
t_inicio_reg = 0.0
inicio_reg_dt = None
ultima_sesion = None  # dict con lo necesario para exportar el PDF

tiempos = deque(maxlen=400)
datos_angulo = deque(maxlen=400)
datos_fuerza = deque(maxlen=400)

# ============================================================================
#  INTERFAZ PRINCIPAL
# ============================================================================
root = tk.Tk()
root.title("ErgoWrist - Monitor HC-05 Bluetooth")
root.geometry("1000x940")
root.minsize(900, 820)
root.configure(bg="#F4F7F6")
root.withdraw()              # se muestra al iniciar sesion

estilo = ttk.Style()
estilo.theme_use("clam")

var_lim_ang = tk.StringVar(value=f"{LIMITE_ANGULO:g}")
var_lim_fza = tk.StringVar(value=f"{LIMITE_FUERZA_N:g}")
var_invertir = tk.BooleanVar(value=INVERTIR_SIGNO_ANGULO)

# --- Encabezado ---
header_frame = tk.Frame(root, bg="#2C8169", pady=10)
header_frame.pack(fill="x")
tk.Label(header_frame, text="SISTEMA DE MONITOREO CLÍNICO", font=("Segoe UI", 13, "bold"),
         bg="#2C8169", fg="white").pack()
tk.Label(header_frame,
         text="Evaluación Biomecánica: Ángulo Pitch (BNO055) y Fuerza (FSR en Newtons) - HC-05",
         font=("Segoe UI", 9), bg="#2C8169", fg="#D6EFE6").pack()
fila_usuario = tk.Frame(header_frame, bg="#2C8169")
fila_usuario.pack(pady=(4, 0))
lbl_usuario = tk.Label(fila_usuario, text="", font=("Segoe UI", 9, "bold"), bg="#2C8169", fg="white")
lbl_usuario.pack(side="left", padx=8)
tk.Button(fila_usuario, text="Cerrar sesión", command=lambda: cerrar_sesion(),
          bg="#1F5F4C", fg="white", font=("Segoe UI", 8, "bold"), padx=6).pack(side="left")

# --- Panel de conexion ---
control_frame = tk.Frame(root, bg="#E2E8F0", pady=8, padx=15)
control_frame.pack(fill="x")

lbl_estado = tk.Label(control_frame, text="Estado: Desconectado",
                      font=("Segoe UI", 10, "bold"), bg="#E2E8F0", fg="#C53030")
lbl_estado.pack(side="left")

lbl_aviso = tk.Label(control_frame, text="", font=("Segoe UI", 9), bg="#E2E8F0", fg="#975A16")
lbl_aviso.pack(side="left", padx=15)

btn_conectar = tk.Button(control_frame, text="Conectar HC-05", command=lambda: gestionar_conexion(),
                         bg="#2B7A78", fg="white", font=("Segoe UI", 9, "bold"), width=15)
btn_conectar.pack(side="right", padx=5)

lbl_descartadas = tk.Label(control_frame, text="Líneas dañadas descartadas: 0",
                           font=("Segoe UI", 8), bg="#E2E8F0", fg="#4A5568")
lbl_descartadas.pack(side="right", padx=10)

# --- Banner de zona de riesgo (la alerta es visual: color, borde parpadeante y mensaje) ---
banner = tk.Frame(root, bg="#718096", highlightthickness=0, highlightbackground="#1A202C")
banner.pack(fill="x", padx=15, pady=(10, 0))
lbl_zona = tk.Label(banner, text="Sin datos", font=("Segoe UI", 17, "bold"),
                    bg="#718096", fg="white", anchor="w", padx=14, pady=(6))
lbl_zona.pack(fill="x")
lbl_zona_msg = tk.Label(banner, text="Conecta el HC-05 para comenzar", font=("Segoe UI", 11),
                        bg="#718096", fg="white", anchor="w", padx=14, pady=(0))
lbl_zona_msg.pack(fill="x", pady=(0, 6))

# --- Tarjetas de metricas ---
content_frame = tk.Frame(root, bg="#F4F7F6", padx=15, pady=6)
content_frame.pack(fill="both", expand=True)

metrics_frame = tk.Frame(content_frame, bg="#F4F7F6")
metrics_frame.pack(fill="x", pady=4)
for c in range(4):
    metrics_frame.columnconfigure(c, weight=1, uniform="cards")


def crear_tarjeta(col, titulo, texto, color, tam=20, nota=None):
    card = tk.Frame(metrics_frame, bg="white", bd=1, relief="solid", padx=10, pady=6)
    card.grid(row=0, column=col, sticky="nsew", padx=(0 if col == 0 else 5, 0 if col == 3 else 5))
    tk.Label(card, text=titulo, font=("Segoe UI", 9, "bold"), bg="white", fg="#003366").pack(anchor="w")
    lbl = tk.Label(card, text=texto, font=("Segoe UI", tam, "bold"), bg="white", fg=color)
    lbl.pack(anchor="w")
    lbl_nota = None
    if nota is not None:
        lbl_nota = tk.Label(card, text=nota, font=("Segoe UI", 8), bg="white", fg="#718096",
                            wraplength=210, justify="left")
        lbl_nota.pack(anchor="w")
    return lbl, lbl_nota


lbl_bno_val, _ = crear_tarjeta(0, "Ángulo Pitch (BNO055)", "0.0°", "#2B7A78")
NOTA_FSR = ("Valor aproximado (tabla sin calibrar con pesas)"
            if not FSR_CALIBRADO_CON_PESAS else "Calibrado con pesas")
lbl_fsr_val, lbl_fsr_nota = crear_tarjeta(1, "Fuerza Aplicada (FSR)", "0.00 N", "#17B978", nota=NOTA_FSR)
lbl_cal_val, _ = crear_tarjeta(2, "Calibración BNO055 (0-3)", "--", "#4A5568", tam=13)
lbl_adc_val, _ = crear_tarjeta(3, "FSR crudo (ADC 0-4095)", "--", "#4A5568")

# --- Graficas ---
fig = Figure(figsize=(7, 4.4), constrained_layout=True)
fig.patch.set_facecolor("#F4F7F6")
ax1, ax2 = fig.subplots(2, 1)

ax1.set_facecolor("white")
(line_angulo,) = ax1.plot([], [], color="#2B7A78", linewidth=2)
lin_ang_hi = ax1.axhline(LIMITE_ANGULO, color="#C53030", linestyle="--", linewidth=1.2)
lin_ang_lo = ax1.axhline(-LIMITE_ANGULO, color="#C53030", linestyle="--", linewidth=1.2)
ax1.set_title("Ángulo Pitch (°)  —  líneas rojas: umbral", fontsize=10,
              color="#003366", fontweight="bold")
ax1.set_ylim(-60, 60)
ax1.grid(True, linestyle="--", alpha=0.5)

ax2.set_facecolor("white")
(line_fuerza,) = ax2.plot([], [], color="#17B978", linewidth=2)
lin_fza = ax2.axhline(LIMITE_FUERZA_N, color="#C53030", linestyle="--", linewidth=1.2)
ax2.set_title("Fuerza Aplicada (N)  —  línea roja: umbral", fontsize=10,
              color="#003366", fontweight="bold")
ax2.set_ylim(0, 10)
ax2.grid(True, linestyle="--", alpha=0.5)

canvas_frame = tk.Frame(content_frame, bg="white", bd=1, relief="solid")
canvas_frame.pack(fill="both", expand=True, pady=6)
canvas = FigureCanvasTkAgg(fig, master=canvas_frame)
canvas.get_tk_widget().pack(fill="both", expand=True)

# --- Panel inferior: umbrales + acciones ---
panel = tk.Frame(root, bg="#E2E8F0", padx=15, pady=8)
panel.pack(fill="x")

fila1 = tk.Frame(panel, bg="#E2E8F0")
fila1.pack(fill="x", pady=(0, 6))
tk.Label(fila1, text="Límite ángulo (°):", bg="#E2E8F0", font=("Segoe UI", 9)).pack(side="left")
ttk.Spinbox(fila1, from_=5, to=85, increment=1, width=5, textvariable=var_lim_ang).pack(side="left", padx=(4, 14))
tk.Label(fila1, text="Límite fuerza (N):", bg="#E2E8F0", font=("Segoe UI", 9)).pack(side="left")
ttk.Spinbox(fila1, from_=0.5, to=20, increment=0.5, width=5, textvariable=var_lim_fza).pack(side="left", padx=(4, 14))
tk.Checkbutton(fila1, text="Invertir signo del ángulo", variable=var_invertir, bg="#E2E8F0",
               font=("Segoe UI", 9)).pack(side="left", padx=(0, 14))

fila2 = tk.Frame(panel, bg="#E2E8F0")
fila2.pack(fill="x")


def boton(padre, texto, cmd, color="#4A5568"):
    b = tk.Button(padre, text=texto, command=cmd, bg=color, fg="white",
                  font=("Segoe UI", 9, "bold"), padx=8)
    b.pack(side="left", padx=(0, 6))
    return b


boton(fila2, "Tara FSR (cero de fuerza)", lambda: enviar_comando("Z"))
boton(fila2, "Cero de ángulo (posición neutra)", lambda: fijar_cero_angulo(), "#2C5282")
boton(fila2, "Vibración órtesis on/off", lambda: enviar_comando("M"))

fila3 = tk.Frame(panel, bg="#E2E8F0")
fila3.pack(fill="x", pady=(6, 0))
btn_registro = boton(fila3, "● Iniciar registro", lambda: alternar_registro(), "#2B7A78")
btn_pdf = boton(fila3, "Exportar PDF", lambda: exportar_pdf(), "#2C5282")
btn_pdf.config(state="disabled")
boton(fila3, "PDF de una sesión guardada…", lambda: exportar_pdf_guardado(), "#2C5282")
lbl_registro = tk.Label(fila3, text="", bg="#E2E8F0", fg="#C53030", font=("Segoe UI", 9, "bold"))
lbl_registro.pack(side="left", padx=8)
lbl_cero = tk.Label(fila3, text="", bg="#E2E8F0", fg="#2D3748", font=("Segoe UI", 9))
lbl_cero.pack(side="right")


# ============================================================================
#  ACCIONES
# ============================================================================
def en_gui(fn):
    """Ejecuta fn en el hilo de la interfaz (seguro desde el hilo serial)."""
    try:
        root.after(0, fn)
    except Exception:
        pass


def _num(var, defecto):
    try:
        return float(var.get().replace(",", "."))
    except ValueError:
        return defecto


def leer_parametros():
    return {
        "limite_angulo": _num(var_lim_ang, LIMITE_ANGULO),
        "limite_fuerza": _num(var_lim_fza, LIMITE_FUERZA_N),
        "gracia_naranja": GRACIA_NARANJA_S,
        "vib_naranja_extra": VIBRACION_NARANJA_EXTRA_S,
        "gracia_roja": GRACIA_ROJA_S,
        "amarilla_continuo": AMARILLA_CONTINUO_S,
        "amarilla_acumulado": AMARILLA_ACUMULADO_S,
    }


def mostrar_aviso(texto):
    """Mensajes del firmware que no son telemetria (BNO_DIAG, TARA_OK, ...)."""
    def _m():
        if texto.startswith("BNO_OK"):
            lbl_aviso.config(text="")
            return
        lbl_aviso.config(text=texto)
        if not texto.startswith("BNO_DIAG"):  # el diagnostico se queda hasta BNO_OK
            root.after(4000, lambda: lbl_aviso.config(text="")
                       if lbl_aviso.cget("text") == texto else None)
    en_gui(_m)


def carpeta_usuario():
    nombre = usuario_actual["usuario"] if usuario_actual else "sin_usuario"
    return os.path.join(CARPETA_REGISTROS, nombre)


def actualizar_lbl_cero():
    lbl_cero.config(text=f"Cero de ángulo (pitch): {offset_pitch:.1f}°")


def cargar_calibracion():
    global offset_pitch
    try:
        with open(ARCHIVO_CAL, encoding="utf-8") as f:
            offset_pitch = float(json.load(f).get("offset_pitch", 0.0))
    except (OSError, ValueError, AttributeError):
        pass


def fijar_cero_angulo():
    """La posicion actual de la muneca pasa a ser 0° (posicion neutra)."""
    global offset_pitch
    if ultimo_pitch is None:
        mostrar_aviso("Aún no hay datos del BNO055")
        return
    offset_pitch = ultimo_pitch
    motor.reset()
    try:
        with open(ARCHIVO_CAL, "w", encoding="utf-8") as f:
            json.dump({"offset_pitch": offset_pitch}, f)
    except OSError:
        pass
    actualizar_lbl_cero()
    mostrar_aviso("Cero de ángulo fijado en la posición actual")


def contar_descartada():
    global descartadas
    descartadas += 1
    en_gui(lambda n=descartadas: lbl_descartadas.config(text=f"Líneas dañadas descartadas: {n}"))


def enviar_comando(c):
    if not (conexion_activa and serial_conexion):
        mostrar_aviso("Conecta el HC-05 primero")
        return
    try:
        serial_conexion.write(c.encode("ascii"))
    except Exception as e:
        mostrar_aviso(f"No se pudo enviar: {e}")


def _parpadeo():
    """Mientras hay alarma, el borde del banner late para llamar la atencion (sin sonido)."""
    global _fase_parpadeo
    if alarma_activa:
        _fase_parpadeo = not _fase_parpadeo
        banner.config(highlightthickness=9 if _fase_parpadeo else 3)
    root.after(500, _parpadeo)


def procesar_trama_datos(linea):
    """Se llama desde el hilo serial por cada linea recibida."""
    global sin_suma_seguidas
    print(f"-> Trama recibida: {repr(linea)}")

    if not any(k in linea for k in ("Roll:", "Pitch:", "FSR:")):
        # No es telemetria: solo se muestran los mensajes conocidos del firmware
        if linea.startswith(MENSAJES_VALIDOS):
            mostrar_aviso(linea)
        else:
            contar_descartada()
        return

    valida, payload = verificar_checksum(linea)
    if not valida:
        contar_descartada()
        if "*" not in linea:   # varias lineas seguidas sin suma => la placa tiene el firmware viejo
            sin_suma_seguidas += 1
            if sin_suma_seguidas == LINEAS_SIN_SUMA_PARA_AVISAR:
                mostrar_aviso(AVISO_FW_VIEJO)
        return
    sin_suma_seguidas = 0

    datos = parsear_trama(payload)
    if (datos is None or not all(k in datos for k in ("pitch", "fsr"))
            or not valores_plausibles(datos)):
        contar_descartada()
        return
    en_gui(lambda d=datos: procesar_muestra(d))


def mostrar_sin_bno(d):
    """El firmware avisa BNO:0 -> el BNO055 no responde. No se muestran ni se graban angulos falsos (ceros)."""
    global alarma_activa
    alarma_activa = 0
    gris = "#718096"
    banner.config(bg=gris, highlightthickness=0)
    lbl_zona.config(text="BNO055 sin respuesta", bg=gris, fg="white")
    lbl_zona_msg.config(text="Revisa 3,3 V, GND, SDA (PB7) y SCL (PB6) del sensor. "
                             "La placa lo reintenta cada 2 s y se recupera sola.",
                        bg=gris, fg="white", font=("Segoe UI", 11))
    lbl_bno_val.config(text="--")
    lbl_cal_val.config(text="--")
    lbl_fsr_val.config(text=f"{d['fsr']:.2f} N")
    if d.get("adc") is not None:
        lbl_adc_val.config(text=f"{d['adc']:.0f}")


def procesar_muestra(d):
    """Corre en el hilo de la interfaz: riesgo, pantalla y grabacion."""
    global ultimo_pitch, alarma_activa
    if d.get("bno", 1) == 0:
        mostrar_sin_bno(d)
        return
    t = time.monotonic() - T0
    ultimo_pitch = d["pitch"]                                     # valor crudo del BNO055
    # Pitch relativo a la posicion neutra de la muneca (boton "Cero de ángulo")
    angulo = normalizar_angulo(ultimo_pitch - offset_pitch)
    if var_invertir.get():            # signo contrario segun como quedo montado el sensor
        angulo = -angulo
    fuerza = d["fsr"]
    p = leer_parametros()

    zona, visual, haptica, cont = motor.actualizar(t, angulo, fuerza, p)
    alarma = 2 if haptica else (1 if visual else 0)
    alarma_activa = alarma

    # --- banner: la alerta es solo visual ---
    _, nombre_largo, fondo, texto_color = ZONAS[zona]
    banner.config(bg=fondo)
    if not alarma:
        banner.config(highlightthickness=0)
    lbl_zona.config(text=("⚠ ALERTA — " if alarma else "") + nombre_largo,
                    bg=fondo, fg=texto_color)
    lbl_zona_msg.config(text=mensaje_zona(zona, alarma, cont, motor.acum_amarilla, p) +
                        ("   · vibración activa en la órtesis" if haptica else ""),
                        bg=fondo, fg=texto_color,
                        font=("Segoe UI", 12 if alarma else 11, "bold" if alarma else "normal"))

    # --- tarjetas ---
    lbl_bno_val.config(text=f"{angulo:.1f}°")
    lbl_fsr_val.config(text=f"{fuerza:.2f} N", fg="#C53030" if fuerza > p["limite_fuerza"] else "#17B978")
    if vig_fsr.actualizar(t, fuerza):
        lbl_fsr_nota.config(text="⚠ Fuera del rango del FSR (>20 N): revisa que la resistencia "
                                 "de 10 kΩ vaya del pin del FSR a GND", fg="#C53030")
    else:
        lbl_fsr_nota.config(text=NOTA_FSR, fg="#718096")
    cal = d.get("cal")
    if isinstance(cal, str) and len(cal) == 4 and cal.isdigit():
        lbl_cal_val.config(text=f"Sis {cal[0]}  Giro {cal[1]}  Acel {cal[2]}  Mag {cal[3]}")
    adc = d.get("adc")
    if adc is not None:
        lbl_adc_val.config(text=f"{adc:.0f}")
    elif lbl_aviso.cget("text") != AVISO_FW_VIEJO:   # la placa corre el firmware viejo
        lbl_aviso.config(text=AVISO_FW_VIEJO)

    # --- graficas ---
    tiempos.append(t)
    datos_angulo.append(angulo)
    datos_fuerza.append(fuerza)
    xs = list(tiempos)
    line_angulo.set_data(xs, list(datos_angulo))
    line_fuerza.set_data(xs, list(datos_fuerza))
    lim_a, lim_f = p["limite_angulo"], p["limite_fuerza"]
    lin_ang_hi.set_ydata([lim_a, lim_a])
    lin_ang_lo.set_ydata([-lim_a, -lim_a])
    lin_fza.set_ydata([lim_f, lim_f])
    for ax in (ax1, ax2):
        ax.set_xlim(max(0.0, t - VENTANA_GRAFICA_S), max(t, VENTANA_GRAFICA_S))
    m_ang = max(30.0, lim_a * 1.5, max(abs(v) for v in datos_angulo) * 1.15)
    ax1.set_ylim(-min(m_ang, 185.0), min(m_ang, 185.0))
    ax2.set_ylim(0, max(10.0, lim_f * 1.5, max(datos_fuerza) * 1.15))
    canvas.draw_idle()

    # --- grabacion ---
    if grabando:
        registro.append((t - t_inicio_reg, angulo, fuerza, zona, alarma))
        lbl_registro.config(text=f"● Grabando {int(t - t_inicio_reg)} s")


def _meta_sesion(inicio, p):
    return {"usuario": usuario_actual["usuario"], "nombre": usuario_actual["nombre"],
            "inicio": inicio.isoformat(timespec="seconds"),
            "limite_angulo": f"{p['limite_angulo']:g}", "limite_fuerza": f"{p['limite_fuerza']:g}"}


def alternar_registro():
    global grabando, registro, t_inicio_reg, inicio_reg_dt, ultima_sesion
    if not grabando:
        if not conexion_activa:
            messagebox.showinfo("Registro", "Conecta el HC-05 antes de iniciar un registro.")
            return
        registro = []
        t_inicio_reg = time.monotonic() - T0
        inicio_reg_dt = datetime.now()
        motor.reset()
        grabando = True
        btn_registro.config(text="■ Detener y guardar", bg="#C53030")
        return

    grabando = False
    btn_registro.config(text="● Iniciar registro", bg="#2B7A78")
    lbl_registro.config(text="")
    if len(registro) < 2:
        messagebox.showinfo("Registro", "No se recibieron datos suficientes para guardar.")
        return
    p = leer_parametros()
    nombre_csv = f"ergowrist_{inicio_reg_dt:%Y%m%d_%H%M%S}.csv"
    ruta = guardar_csv(os.path.join(carpeta_usuario(), nombre_csv), registro,
                       _meta_sesion(inicio_reg_dt, p))
    ultima_sesion = {"reg": list(registro), "inicio": inicio_reg_dt, "params": p}
    btn_pdf.config(state="normal")
    mostrar_aviso(f"Registro guardado: {ruta}")
    if messagebox.askyesno("Registro guardado",
                           f"Datos guardados en:\n{ruta}\n\n¿Quieres exportar el PDF ahora?"):
        exportar_pdf()


def _guardar_pdf(perfil, inicio, reg, p):
    sug = f"ergowrist_{inicio:%Y%m%d_%H%M%S}.pdf"
    ruta = filedialog.asksaveasfilename(defaultextension=".pdf", initialfile=sug,
                                        initialdir=carpeta_usuario(),
                                        filetypes=[("PDF", "*.pdf")])
    if not ruta:
        return
    try:
        generar_pdf(ruta, perfil, inicio, reg, p)
    except Exception as e:
        messagebox.showerror("PDF", f"No se pudo crear el PDF:\n{e}")
        return
    mostrar_aviso(f"PDF guardado: {ruta}")
    try:
        os.startfile(ruta)  # abre el visor (Windows)
    except Exception:
        pass


def exportar_pdf():
    if not ultima_sesion:
        messagebox.showinfo("PDF", "Primero graba una sesión.")
        return
    _guardar_pdf(usuario_actual, ultima_sesion["inicio"], ultima_sesion["reg"], ultima_sesion["params"])


def exportar_pdf_guardado():
    """Rehace el PDF de una sesion ya guardada en CSV (sirve aunque hayas cerrado el programa)."""
    ruta = filedialog.askopenfilename(initialdir=carpeta_usuario(), title="Elige una sesión guardada",
                                      filetypes=[("Sesiones ErgoWrist", "*.csv")])
    if not ruta:
        return
    try:
        reg, meta = leer_csv(ruta)
    except OSError as e:
        messagebox.showerror("PDF", f"No se pudo leer el archivo:\n{e}")
        return
    if len(reg) < 2:
        messagebox.showinfo("PDF", "Ese archivo no tiene datos de sesión válidos.")
        return
    try:
        inicio = datetime.fromisoformat(meta["inicio"])
    except (KeyError, ValueError):
        inicio = datetime.fromtimestamp(os.path.getmtime(ruta))
    p = leer_parametros()
    for clave_meta, clave_p in (("limite_angulo", "limite_angulo"), ("limite_fuerza", "limite_fuerza")):
        try:
            p[clave_p] = float(meta[clave_meta])      # los umbrales con que se grabo esa sesion
        except (KeyError, ValueError):
            pass
    perfil = {"usuario": meta.get("usuario", usuario_actual["usuario"]),
              "nombre": meta.get("nombre", usuario_actual["nombre"])}
    _guardar_pdf(perfil, inicio, reg, p)


# ============================================================================
#  CONEXION SERIAL
# ============================================================================
def gestionar_conexion():
    global conexion_activa
    if not conexion_activa:
        threading.Thread(target=hilo_conexion_serial, daemon=True).start()
    else:
        conexion_activa = False  # el hilo se cierra solo y deja la interfaz lista


def hilo_conexion_serial():
    global serial_conexion, conexion_activa, buffer_datos
    error_msg = None
    try:
        en_gui(lambda: lbl_estado.config(text=f"Conectando a {PUERTO_COM}...", fg="#D69E2E"))
        serial_conexion = serial.Serial(PUERTO_COM, BAUD_RATE, timeout=1)
        conexion_activa = True
        en_gui(lambda: lbl_estado.config(text=f"Estado: Conectado (HC-05 en {PUERTO_COM})", fg="#2F855A"))
        en_gui(lambda: btn_conectar.config(text="Desconectar", bg="#C53030"))

        buffer_datos = ""
        while conexion_activa:
            n = serial_conexion.in_waiting
            if n > 0:
                chunk = serial_conexion.read(n).decode("utf-8", errors="ignore")
                buffer_datos += chunk
                while "\n" in buffer_datos:
                    linea, buffer_datos = buffer_datos.split("\n", 1)
                    linea = linea.strip()
                    if linea:
                        procesar_trama_datos(linea)
            else:
                time.sleep(0.01)  # evita ocupar el 100% de un nucleo
    except Exception as e:
        error_msg = str(e)
    finally:
        conexion_activa = False
        try:
            if serial_conexion:
                serial_conexion.close()
        except Exception:
            pass
        serial_conexion = None
        if error_msg:
            en_gui(lambda m=error_msg: lbl_estado.config(text=f"Estado: Error ({m})", fg="#C53030"))
        else:
            en_gui(lambda: lbl_estado.config(text="Estado: Desconectado", fg="#C53030"))
        en_gui(lambda: btn_conectar.config(text="Conectar HC-05", bg="#2B7A78"))


# ============================================================================
#  INICIO DE SESION Y REGISTRO
# ============================================================================
def limpiar_estado_sesion():
    """Deja la pantalla y los datos como nuevos (al entrar o salir de una cuenta)."""
    global alarma_activa, ultima_sesion, registro, grabando, ultimo_pitch
    alarma_activa = 0
    grabando = False
    registro = []
    ultima_sesion = None
    ultimo_pitch = None
    motor.reset()
    vig_fsr.t_desde = None
    for q in (tiempos, datos_angulo, datos_fuerza):
        q.clear()
    line_angulo.set_data([], [])
    line_fuerza.set_data([], [])
    canvas.draw_idle()
    banner.config(bg="#718096", highlightthickness=0)
    lbl_zona.config(text="Sin datos", bg="#718096", fg="white")
    lbl_zona_msg.config(text="Conecta el HC-05 para comenzar", bg="#718096", fg="white",
                        font=("Segoe UI", 11))
    lbl_bno_val.config(text="0.0°")
    lbl_fsr_val.config(text="0.00 N", fg="#17B978")
    lbl_fsr_nota.config(text=NOTA_FSR, fg="#718096")
    btn_registro.config(text="● Iniciar registro", bg="#2B7A78")
    btn_pdf.config(state="disabled")
    lbl_registro.config(text="")


def cerrar_sesion():
    global conexion_activa, usuario_actual
    if grabando and not messagebox.askyesno(
            "Cerrar sesión", "Hay un registro en curso que no se ha guardado.\n¿Cerrar sesión de todos modos?"):
        return
    conexion_activa = False          # el hilo serial se cierra solo
    usuario_actual = None
    limpiar_estado_sesion()
    mostrar_login()


def mostrar_login():
    """Ventana de acceso con dos pestanas: iniciar sesion / registrarse."""
    root.withdraw()
    win = tk.Toplevel(root)
    win.title("ErgoWrist — Acceso")
    win.configure(bg="#F4F7F6")
    win.resizable(False, False)
    ancho, alto = 400, 470
    try:
        x = (win.winfo_screenwidth() - ancho) // 2
        y = (win.winfo_screenheight() - alto) // 2
        win.geometry(f"{ancho}x{alto}+{x}+{y}")
    except Exception:
        win.geometry(f"{ancho}x{alto}")
    win.protocol("WM_DELETE_WINDOW", lambda: (win.destroy(), root.destroy()))

    tk.Label(win, text="ErgoWrist", font=("Segoe UI", 20, "bold"), bg="#F4F7F6", fg="#2C8169").pack(pady=(18, 0))
    tk.Label(win, text="Órtesis de muñeca inteligente", font=("Segoe UI", 10),
             bg="#F4F7F6", fg="#4A5568").pack(pady=(0, 8))

    nb = ttk.Notebook(win)
    nb.pack(fill="both", expand=True, padx=18, pady=(0, 6))
    tab_login = tk.Frame(nb, bg="white", padx=18, pady=14)
    tab_reg = tk.Frame(nb, bg="white", padx=18, pady=14)
    nb.add(tab_login, text="  Iniciar sesión  ")
    nb.add(tab_reg, text="  Registrarse  ")

    lbl_msg = tk.Label(win, text="", font=("Segoe UI", 9), bg="#F4F7F6", fg="#C53030",
                       wraplength=360, justify="left")
    lbl_msg.pack(fill="x", padx=20, pady=(0, 10))

    def campo(padre, etiqueta, oculto=False):
        tk.Label(padre, text=etiqueta, bg="white", fg="#2D3748", font=("Segoe UI", 9)).pack(anchor="w", pady=(6, 0))
        var = tk.StringVar()
        e = tk.Entry(padre, textvariable=var, width=34, show="•" if oculto else "", font=("Segoe UI", 10))
        e.pack(anchor="w")
        return var, e

    v_user, e_user = campo(tab_login, "Usuario")
    v_pass, e_pass = campo(tab_login, "Contraseña", oculto=True)

    r_nombre, _ = campo(tab_reg, "Nombre completo")
    r_user, _ = campo(tab_reg, "Usuario (3 a 20 caracteres)")
    r_pass, _ = campo(tab_reg, "Contraseña (mínimo 6)", oculto=True)
    r_pass2, e_pass2 = campo(tab_reg, "Repite la contraseña", oculto=True)

    def entrar_con(perfil):
        global usuario_actual
        usuario_actual = perfil
        lbl_usuario.config(text=f"Usuario: {perfil['nombre']}  ({perfil['usuario']})")
        limpiar_estado_sesion()
        actualizar_lbl_cero()
        win.destroy()
        root.deiconify()

    def accion_login(_evento=None):
        ok, msg, perfil = gestor.autenticar(v_user.get(), v_pass.get())
        if not ok:
            lbl_msg.config(text=msg, fg="#C53030")
            v_pass.set("")
            return
        entrar_con(perfil)

    def accion_registro(_evento=None):
        ok, msg = gestor.registrar(r_user.get(), r_nombre.get(), r_pass.get(), r_pass2.get())
        if not ok:
            lbl_msg.config(text=msg, fg="#C53030")
            return
        v_user.set(r_user.get().strip())
        v_pass.set("")
        for v in (r_nombre, r_user, r_pass, r_pass2):
            v.set("")
        nb.select(tab_login)
        lbl_msg.config(text="Cuenta creada. Inicia sesión con tu usuario y contraseña.", fg="#2F855A")
        e_pass.focus_set()

    tk.Button(tab_login, text="Entrar", command=accion_login, bg="#2B7A78", fg="white",
              font=("Segoe UI", 10, "bold"), width=16).pack(pady=(16, 0))
    tk.Button(tab_reg, text="Crear cuenta", command=accion_registro, bg="#2C5282", fg="white",
              font=("Segoe UI", 10, "bold"), width=16).pack(pady=(16, 0))
    e_pass.bind("<Return>", accion_login)
    e_user.bind("<Return>", accion_login)
    e_pass2.bind("<Return>", accion_registro)
    e_user.focus_set()


def cerrar_ventana():
    global conexion_activa
    if grabando and not messagebox.askyesno(
            "Salir", "Hay un registro en curso que no se ha guardado.\n¿Salir de todos modos?"):
        return
    conexion_activa = False
    root.destroy()


cargar_calibracion()
actualizar_lbl_cero()
root.protocol("WM_DELETE_WINDOW", cerrar_ventana)
_parpadeo()
mostrar_login()
root.mainloop()