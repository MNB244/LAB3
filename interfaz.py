import threading
import tkinter as tk
from tkinter import ttk, messagebox
import matplotlib.pyplot as plt
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
import socket
import asyncio
from bleak import BleakClient, BleakScanner

# Linea para inicializar -- python interfaz.py

# --- CONFIGURACIÓN DE CONEXIÓN ---
ESP32_IP = "192.168.4.1"
ESP32_PORT = 23

BLE_DEVICE_NAME = "ErgoWristh_BLE"
CHARACTERISTIC_UUID = "2A6E"

conexion_activa = False
socket_conexion = None
ble_client = None
loop_ble = None
buffer_datos = ""

angulo_actual = 0.0
peso_g_actual = 0.0

root = tk.Tk()
root.title("ErgoWrist - Monitor Biomecánico (Wi-Fi / BLE)")
root.geometry("800x720")
root.configure(bg="#F4F7F6")

estilo = ttk.Style()
estilo.theme_use("clam")

header_frame = tk.Frame(root, bg="#2C8169", pady=12)
header_frame.pack(fill="x")

lbl_title = tk.Label(header_frame, text="SISTEMA DE MONITOREO CLÍNICO", font=("Segoe UI", 13, "bold"), bg="#2C8169", fg="white")
lbl_title.pack()
lbl_subtitle = tk.Label(header_frame, text="Evaluación Biomecánica: Ángulo (BNO055) y Fuerza (FSR en Gramos) - Dual Wi-Fi / BLE", font=("Segoe UI", 9), bg="#2C8169", fg="#A0C4DF")
lbl_subtitle.pack()

control_frame = tk.Frame(root, bg="#E2E8F0", pady=8, padx=15)
control_frame.pack(fill="x")

lbl_estado = tk.Label(control_frame, text="Estado: Desconectado", font=("Segoe UI", 10, "bold"), bg="#E2E8F0", fg="#C53030")
lbl_estado.pack(side="left")

right_control_frame = tk.Frame(control_frame, bg="#E2E8F0")
right_control_frame.pack(side="right")

tk.Label(right_control_frame, text="Modo:", font=("Segoe UI", 9, "bold"), bg="#E2E8F0", fg="#333333").pack(side="left", padx=5)

tipo_conexion_var = tk.StringVar(value="Wi-Fi (TCP)")
combo_conexion = ttk.Combobox(right_control_frame, textvariable=tipo_conexion_var, values=["Wi-Fi (TCP)", "BLE (Bluetooth)"], state="readonly", width=15)
combo_conexion.pack(side="left", padx=5)

def gestionar_conexion():
    global conexion_activa
    if not conexion_activa:
        modo = tipo_conexion_var.get()
        if modo == "Wi-Fi (TCP)":
            threading.Thread(target=hilo_conexion_tcp, daemon=True).start()
        else:
            threading.Thread(target=hilo_conexion_ble, daemon=True).start()
    else:
        desconectar_todo()

def desconectar_todo():
    global conexion_activa, socket_conexion, ble_client, loop_ble
    conexion_activa = False
    
    if socket_conexion:
        try:
            socket_conexion.close()
        except:
            pass
        socket_conexion = None

    if ble_client and loop_ble:
        try:
            asyncio.run_coroutine_threadsafe(ble_client.disconnect(), loop_ble)
        except:
            pass

    lbl_estado.config(text="Estado: Desconectado", fg="#C53030")
    btn_conectar.config(text="Conectar", bg="#2B7A78")
    combo_conexion.config(state="readonly")

btn_conectar = tk.Button(right_control_frame, text="Conectar", command=gestionar_conexion, bg="#2B7A78", fg="white", font=("Segoe UI", 9, "bold"), width=12)
btn_conectar.pack(side="left", padx=5)

content_frame = tk.Frame(root, bg="#F4F7F6", padx=15, pady=10)
content_frame.pack(fill="both", expand=True)

metrics_frame = tk.Frame(content_frame, bg="#F4F7F6")
metrics_frame.pack(fill="x", pady=5)

# Tarjeta BNO055
card_bno = tk.Frame(metrics_frame, bg="white", bd=1, relief="solid", padx=10, pady=8)
card_bno.pack(side="left", fill="both", expand=True, padx=(0, 5))
tk.Label(card_bno, text="Ángulo Actual (BNO055)", font=("Segoe UI", 9, "bold"), bg="white", fg="#003366").pack(anchor="w")
lbl_bno_val = tk.Label(card_bno, text="0.0°", font=("Segoe UI", 20, "bold"), bg="white", fg="#2B7A78")
lbl_bno_val.pack(anchor="w")

# Tarjeta FSR (Gramos)
card_fsr = tk.Frame(metrics_frame, bg="white", bd=1, relief="solid", padx=10, pady=8)
card_fsr.pack(side="right", fill="both", expand=True, padx=(5, 0))
tk.Label(card_fsr, text="Fuerza Aplicada (FSR)", font=("Segoe UI", 9, "bold"), bg="white", fg="#003366").pack(anchor="w")
lbl_fsr_val = tk.Label(card_fsr, text="0.0 g", font=("Segoe UI", 20, "bold"), bg="white", fg="#17B978")
lbl_fsr_val.pack(anchor="w")

# Gráficas Matplotlib
fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(7, 3.8), constrained_layout=True)
fig.patch.set_facecolor('#F4F7F6')

max_puntos = 50
tiempo_x = list(range(max_puntos))
datos_angulo = [0] * max_puntos
datos_presion = [0] * max_puntos

ax1.set_facecolor('white')
(line_angulo,) = ax1.plot(tiempo_x, datos_angulo, color='#2B7A78', linewidth=2)
ax1.set_title("Ángulo de Movimiento (°)", fontsize=10, color="#003366", fontweight="bold")
ax1.set_ylim(0, 180)
ax1.grid(True, linestyle="--", alpha=0.5)

ax2.set_facecolor('white')
(line_presion,) = ax2.plot(tiempo_x, datos_presion, color='#17B978', linewidth=2)
ax2.set_title("Fuerza Aplicada (g)", fontsize=10, color="#003366", fontweight="bold")
ax2.set_ylim(0, 2000)  # Rango de 0 a 2000 gramos
ax2.grid(True, linestyle="--", alpha=0.5)

canvas_frame = tk.Frame(content_frame, bg="white", bd=1, relief="solid")
canvas_frame.pack(fill="both", expand=True, pady=10)

canvas = FigureCanvasTkAgg(fig, master=canvas_frame)
canvas.get_tk_widget().pack(fill="both", expand=True)

def procesar_trama_datos(linea):
    global angulo_actual, peso_g_actual
    print(f"-> Trama recibida: {repr(linea)}")
    try:
        pares = linea.split(",")
        datos = {}
        for par in pares:
            if ":" in par:
                k, v = par.split(":")
                # Limpiamos espacios y posibles sufijos o comillas
                clave = k.strip().lower()
                valor = v.strip().replace("g", "").replace("°", "")
                datos[clave] = float(valor)
        
        # Búsqueda flexible de claves para el ángulo
        angulo = float(datos.get("angulo", datos.get("roll", datos.get("angle", 0.0))))
        
        # Búsqueda flexible de claves para la fuerza en gramos
        peso_g = float(datos.get("fuerza", datos.get("fsr", datos.get("gramos", datos.get("peso", 0.0)))))
        
        root.after(0, lambda: actualizar_gui(angulo, peso_g))
    except Exception as e:
        print(f"Error procesando la trama: {e}")

def actualizar_gui(angulo, peso_g):
    lbl_bno_val.config(text=f"{angulo:.1f}°")
    lbl_fsr_val.config(text=f"{peso_g:.1f} g")
    
    datos_angulo.pop(0)
    datos_angulo.append(angulo)
    datos_presion.pop(0)
    datos_presion.append(peso_g)
    
    line_angulo.set_ydata(datos_angulo)
    line_presion.set_ydata(datos_presion)
    
    ax1.relim()
    ax1.autoscale_view(scalex=False, scaley=True)
    ax2.relim()
    ax2.autoscale_view(scalex=False, scaley=True)
    canvas.draw()

def hilo_conexion_tcp():
    global socket_conexion, conexion_activa, buffer_datos
    try:
        root.after(0, lambda: lbl_estado.config(text="Conectando vía Wi-Fi...", fg="#D69E2E"))
        root.after(0, lambda: combo_conexion.config(state="disabled"))
        
        socket_conexion = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        socket_conexion.settimeout(5.0)
        socket_conexion.connect((ESP32_IP, ESP32_PORT))
        socket_conexion.settimeout(None)
        
        conexion_activa = True
        root.after(0, lambda: lbl_estado.config(text="Estado: Conectado (Wi-Fi TCP)", fg="#2F855A"))
        root.after(0, lambda: btn_conectar.config(text="Desconectar", bg="#C53030"))
        
        buffer_datos = ""
        while conexion_activa:
            datos_bytes = socket_conexion.recv(1024)
            if not datos_bytes:
                break
            
            buffer_datos += datos_bytes.decode("utf-8", errors="ignore")
            while "\n" in buffer_datos:
                linea, buffer_datos = buffer_datos.split("\n", 1)
                linea = linea.strip()
                if linea:
                    procesar_trama_datos(linea)
                    
    except Exception as e:
        error_msg = str(e)
        desconectar_todo()
        root.after(0, lambda: lbl_estado.config(text=f"Error Wi-Fi: {error_msg}", fg="#C53030"))

def hilo_conexion_ble():
    global loop_ble
    loop_ble = asyncio.new_event_loop()
    asyncio.set_event_loop(loop_ble)
    try:
        loop_ble.run_until_complete(ejecutar_ble_async())
    except Exception as e:
        print(f"Error en BLE loop: {e}")
        desconectar_todo()

async def ejecutar_ble_async():
    global ble_client, conexion_activa
    root.after(0, lambda: lbl_estado.config(text="Buscando dispositivo BLE...", fg="#D69E2E"))
    root.after(0, lambda: combo_conexion.config(state="disabled"))

    try:
        device = await BleakScanner.find_device_by_name(BLE_DEVICE_NAME, timeout=10.0)
        if not device:
            desconectar_todo()
            root.after(0, lambda: lbl_estado.config(text="Error: No se encontró dispositivo BLE", fg="#C53030"))
            return

        def ble_notification_handler(sender, data):
            try:
                texto = data.decode("utf-8", errors="ignore").strip()
                if texto:
                    procesar_trama_datos(texto)
            except Exception as ex:
                print(f"Error en notificación BLE: {ex}")

        async with BleakClient(device) as client:
            global ble_client
            ble_client = client
            if client.is_connected:
                conexion_activa = True
                root.after(0, lambda: lbl_estado.config(text=f"Estado: Conectado (BLE)", fg="#2F855A"))
                root.after(0, lambda: btn_conectar.config(text="Desconectar", bg="#C53030"))

                await client.start_notify(CHARACTERISTIC_UUID, ble_notification_handler)

                while conexion_activa and client.is_connected:
                    await asyncio.sleep(0.5)
                
                try:
                    await client.stop_notify(CHARACTERISTIC_UUID)
                except:
                    pass
    except Exception as e:
        error_msg = str(e)
        desconectar_todo()
        root.after(0, lambda: lbl_estado.config(text=f"Error BLE: {error_msg}", fg="#C53030"))

    desconectar_todo()

root.mainloop()