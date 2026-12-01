#include "alertas.h"
#include "alertas_config.h"
#include "neopixel.h"
#include <math.h>

/* Motor de riesgo: port a C de la clase MotorRiesgo de interfaz_sensores.py */
static nivel_alerta_t zona_actual = ALERTA_NORMAL;
static uint8_t  zona_valida = 0;        /* 0 = aun no hay zona previa (zona_prev = None) */
static uint32_t t_desde = 0;            /* instante en que se entro a la zona actual     */
static uint32_t t_ult = 0;
static uint8_t  t_ult_valido = 0;
static uint32_t acum_amarilla_ms = 0;

static uint8_t  alarma = 0;             /* 0 ninguna, 1 visual, 2 visual + vibracion */
static uint8_t  sin_sensor = 0;
static uint8_t  silenciado = 0;

/* cache para no reenviar al NeoPixel lo que ya tiene */
static uint8_t  np_r = 0, np_g = 0, np_b = 0, np_valido = 0;

static void neopixel(uint8_t r, uint8_t g, uint8_t b)
{
    if (np_valido && r == np_r && g == np_g && b == np_b) return;
    np_r = r; np_g = g; np_b = b; np_valido = 1;
    NeoPixel_Set(r, g, b);
}

static void vibrador(uint8_t encendido)
{
    HAL_GPIO_WritePin(VIB_GPIO_Port, VIB_Pin, encendido ? GPIO_PIN_SET : GPIO_PIN_RESET);
}

void Alertas_Init(void)
{
    __HAL_RCC_GPIOA_CLK_ENABLE();
    __HAL_RCC_GPIOB_CLK_ENABLE();
    __HAL_RCC_GPIOC_CLK_ENABLE();

    GPIO_InitTypeDef g = {0};
    g.Pin   = VIB_Pin;
    g.Mode  = GPIO_MODE_OUTPUT_PP;
    g.Pull  = GPIO_NOPULL;
    g.Speed = GPIO_SPEED_FREQ_LOW;
    HAL_GPIO_WritePin(VIB_GPIO_Port, VIB_Pin, GPIO_PIN_RESET);   /* apagado desde el primer instante */
    HAL_GPIO_Init(VIB_GPIO_Port, &g);

    NeoPixel_Init();
    np_valido = 0;
    Alertas_Reiniciar();
#if AUTOTEST_ARRANQUE
    Alertas_Autotest();
#endif
}

/* Prueba de cableado: rojo, amarillo, verde, azul y un pulso del motor */
void Alertas_Autotest(void)
{
    neopixel(COLOR_ROJA_R, COLOR_ROJA_G, COLOR_ROJA_B);          HAL_Delay(300);
    neopixel(COLOR_NARANJA_R, COLOR_NARANJA_G, COLOR_NARANJA_B); HAL_Delay(300);
    neopixel(COLOR_AMARILLA_R, COLOR_AMARILLA_G, COLOR_AMARILLA_B); HAL_Delay(300);
    neopixel(COLOR_VERDE_R, COLOR_VERDE_G, COLOR_VERDE_B);       HAL_Delay(300);
    vibrador(1); HAL_Delay(200); vibrador(0);
    neopixel(0, 0, 0);
}

void Alertas_Reiniciar(void)
{
    zona_actual = ALERTA_NORMAL;
    zona_valida = 0;
    t_desde = 0;
    t_ult_valido = 0;
    acum_amarilla_ms = 0;
    alarma = 0;
    sin_sensor = 0;
}

nivel_alerta_t Alertas_NivelActual(void)  { return zona_actual; }
uint8_t        Alertas_AlarmaActual(void) { return alarma; }

void Alertas_AlternarSilencio(void)
{
    silenciado = !silenciado;
    if (silenciado) vibrador(0);
}

void Alertas_SinSensor(void)
{
    /* Igual que la interfaz con BNO:0: no se evalua riesgo con angulos falsos (ceros) */
    sin_sensor = 1;
    alarma = 0;
    zona_valida = 0;
    t_ult_valido = 0;
}

nivel_alerta_t Alertas_Evaluar(float angulo_deg, float fuerza_n)
{
    uint32_t ahora = HAL_GetTick();
    uint8_t fuera  = (fabsf(angulo_deg) > LIM_ANGULO_DEG);
    uint8_t fuerte = (fuerza_n > LIM_FUERZA_N);
    nivel_alerta_t zona = fuera ? (fuerte ? ALERTA_CRITICA : ALERTA_PRECAUCION)
                                : (fuerte ? ALERTA_ALTA    : ALERTA_NORMAL);

    sin_sensor = 0;

    if (!zona_valida || zona != zona_actual) {
        zona_actual = zona;
        zona_valida = 1;
        t_desde = ahora;
    }

    /* dt acotado a 2 s, como en la interfaz */
    uint32_t dt = 0;
    if (t_ult_valido) {
        dt = ahora - t_ult;
        if (dt > 2000UL) dt = 2000UL;
    }
    t_ult = ahora;
    t_ult_valido = 1;
    if (zona == ALERTA_PRECAUCION) acum_amarilla_ms += dt;

    uint32_t cont = ahora - t_desde;
    uint8_t visual = 0, haptica = 0;
    switch (zona) {
        case ALERTA_PRECAUCION:
            visual = (cont >= AMARILLA_CONTINUO_MS) || (acum_amarilla_ms >= AMARILLA_ACUMULADO_MS);
            break;
        case ALERTA_ALTA:
            visual  = (cont >= GRACIA_NARANJA_MS);
            haptica = (cont >= GRACIA_NARANJA_MS + VIB_NARANJA_EXTRA_MS);
            break;
        case ALERTA_CRITICA:
            visual = haptica = (cont >= GRACIA_ROJA_MS);
            break;
        default:
            break;
    }
    alarma = haptica ? 2 : (visual ? 1 : 0);
    return zona_actual;
}

/* Salidas NO bloqueantes: llamar en cada vuelta del while */
void Alertas_Actualizar(void)
{
    uint32_t t = HAL_GetTick();

    if (sin_sensor) {
        neopixel(COLOR_SINSENSOR_R, COLOR_SINSENSOR_G, COLOR_SINSENSOR_B);
        vibrador(0);
        return;
    }

    /* --- NeoPixel: color de la zona; parpadea cuando la alarma visual esta activa --- */
    uint8_t r = 0, g = 0, b = 0;
    switch (zona_actual) {
        case ALERTA_NORMAL:
#if NEOPIXEL_VERDE_ENCENDIDO
            r = COLOR_VERDE_R; g = COLOR_VERDE_G; b = COLOR_VERDE_B;
#endif
            break;
        case ALERTA_PRECAUCION: r = COLOR_AMARILLA_R; g = COLOR_AMARILLA_G; b = COLOR_AMARILLA_B; break;
        case ALERTA_ALTA:       r = COLOR_NARANJA_R;  g = COLOR_NARANJA_G;  b = COLOR_NARANJA_B;  break;
        case ALERTA_CRITICA:    r = COLOR_ROJA_R;     g = COLOR_ROJA_G;     b = COLOR_ROJA_B;     break;
    }
    if (alarma >= 1 && ((t / NEOPIXEL_PARPADEO_MS) & 1)) { r = g = b = 0; }
    neopixel(r, g, b);

    /* --- Motor vibrador: solo con alarma haptica y sin silenciar --- */
    uint8_t vib = 0;
    if (alarma == 2 && !silenciado) {
        if (zona_actual == ALERTA_CRITICA) vib = ((t % VIB_ROJA_PERIODO)    < VIB_ROJA_ON_MS);
        else                               vib = ((t % VIB_NARANJA_PERIODO) < VIB_NARANJA_ON_MS);
    }
    vibrador(vib);
}
