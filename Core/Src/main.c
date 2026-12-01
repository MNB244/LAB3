/* USER CODE BEGIN Header */
/**
  ******************************************************************************
  * @file           : main.c
  * @brief          : Main program body
  ******************************************************************************
  * @attention
  *
  * Copyright (c) 2026 STMicroelectronics.
  * All rights reserved.
  *
  * This software is licensed under terms that can be found in the LICENSE file
  * in the root directory of this software component.
  * If no LICENSE file comes with this software, it is provided AS-IS.
  *
  ******************************************************************************
  */
/* USER CODE END Header */
/* Includes ------------------------------------------------------------------*/
#include "main.h"

/* Private includes ----------------------------------------------------------*/
/* USER CODE BEGIN Includes */
#include "stdio.h"
#include "string.h"
#include "stdlib.h"
#include "math.h"
#include "uart.h"
#include "adc_x.h"
#include "bno055.h"
#include "bno055_stm32.h"
#include "fsr_sensor.h"
#include "bluetooth.h"
#include "alertas.h"
/* USER CODE END Includes */

/* Private typedef -----------------------------------------------------------*/
/* USER CODE BEGIN PTD */

/* USER CODE END PTD */

/* Private define ------------------------------------------------------------*/
/* USER CODE BEGIN PD */
#define PERIODO_LECTURA_MS     50   /* lectura de sensores y evaluacion de alertas */
#define PERIODO_TELEMETRIA_MS 100   /* envio por Bluetooth (a 9600 baud no pasar de ~10 Hz) */
#define PERIODO_VERIF_BNO_MS  500   /* cada cuanto se comprueba que el BNO055 sigue vivo */
#define REINTENTO_BNO_MS     2000   /* cada cuanto se intenta recuperar un BNO055 perdido */
/* USER CODE END PD */

/* Private macro -------------------------------------------------------------*/
/* USER CODE BEGIN PM */

/* USER CODE END PM */

/* Private variables ---------------------------------------------------------*/
ADC_HandleTypeDef hadc1;

I2C_HandleTypeDef hi2c1;

UART_HandleTypeDef huart1;

/* USER CODE BEGIN PV */
char buffer[160];
bno055_vector_t euler = {0};
float fuerza_n = 0.0f;   /* fuerza del FSR en Newtons */
uint8_t bno_ok = 0;
nivel_alerta_t nivel = ALERTA_NORMAL;   /* zona de riesgo 0 verde, 1 amarilla, 2 naranja, 3 roja */
float offset_pitch = 0.0f;              /* cero de angulo (posicion neutra de la muneca) */
/* USER CODE END PV */

/* Private function prototypes -----------------------------------------------*/
void SystemClock_Config(void);
static void MX_GPIO_Init(void);
static void MX_ADC1_Init(void);
static void MX_USART1_UART_Init(void);
static void MX_I2C1_Init(void);
/* USER CODE BEGIN PFP */

/* USER CODE END PFP */

/* Private user code ---------------------------------------------------------*/
/* USER CODE BEGIN 0 */

/* Escribe un float con 1 decimal en dst SIN usar printf de floats
 * (evita tener que activar "-u _printf_float" en el linker). */
static void fmt1(char *dst, size_t n, float v)
{
    int32_t x10 = (int32_t)lroundf(v * 10.0f);
    const char *signo = "";
    if (x10 < 0) { signo = "-"; x10 = -x10; }
    snprintf(dst, n, "%s%ld.%ld", signo, (long)(x10 / 10), (long)(x10 % 10));
}

/* Diagnostico del BNO055: dice si alguien contesta en 0x28 o 0x29 y que ID lee.
 *   0x28:1 -> hay un dispositivo en 0x28 (direccion por defecto de la libreria)
 *   0x29:1 -> el sensor esta en 0x29: cambia BNO055_I2C_ADDR a BNO055_I2C_ADDR_HI en bno055.h
 *   ambos 0 -> no hay respuesta I2C: revisar SDA/SCL, 3.3V, GND
 *   ID:0xA0 -> es un BNO055 sano */
static void bno_diagnostico(void)
{
    char msg[80];
    uint8_t a28 = (HAL_I2C_IsDeviceReady(&hi2c1, 0x28 << 1, 2, 20) == HAL_OK);
    uint8_t a29 = (HAL_I2C_IsDeviceReady(&hi2c1, 0x29 << 1, 2, 20) == HAL_OK);
    uint8_t id = 0;
    bno055_readData(BNO055_CHIP_ID, &id, 1);
    snprintf(msg, sizeof(msg), "BNO_DIAG,0x28:%u,0x29:%u,ID:0x%02X\r\n",
             (unsigned)a28, (unsigned)a29, (unsigned)id);
    BT_EnviarTexto(msg);
}

/* 1 si el BNO055 contesta, tiene el ID correcto y sigue en modo IMU.
 * Si el sensor se reinicia (falla de alimentacion, cable flojo) vuelve a modo CONFIG y entrega
 * todo en cero SIN dar ningun error: esta comprobacion lo detecta. */
static uint8_t bno_vivo(void)
{
    uint8_t id = 0, modo = 0xFF;
    if (HAL_I2C_IsDeviceReady(&hi2c1, BNO055_I2C_ADDR << 1, 2, 10) != HAL_OK) return 0;
    bno055_readData(BNO055_CHIP_ID, &id, 1);
    if (id != BNO055_ID) return 0;
    bno055_readData(BNO055_OPR_MODE, &modo, 1);
    return ((modo & 0x0F) == (uint8_t)BNO055_OPERATION_MODE_IMU);
}

/* Reinicia el BNO055 y lo deja en modo IMU (acelerometro + giroscopio): roll/pitch estables y
 * sin depender del magnetometro (el motor de vibracion y los metales lo perturban).
 * Devuelve 1 si quedo funcionando. */
static uint8_t bno_iniciar(void)
{
    bno055_setup();
    bno055_setOperationMode(BNO055_OPERATION_MODE_IMU);
    HAL_Delay(20);
    return bno_vivo();
}

/* Igual que fmt1 pero con 2 decimales (la fuerza en N necesita mas resolucion) */
static void fmt2(char *dst, size_t n, float v)
{
    int32_t x100 = (int32_t)lroundf(v * 100.0f);
    const char *signo = "";
    if (x100 < 0) { signo = "-"; x100 = -x100; }
    snprintf(dst, n, "%s%ld.%02ld", signo, (long)(x100 / 100), (long)(x100 % 100));
}

/* Lleva un angulo al rango (-180, 180]  (igual que normalizar_angulo de la interfaz) */
static float normalizar_angulo(float a)
{
    a = fmodf(a + 180.0f, 360.0f);
    if (a < 0.0f) a += 360.0f;
    a -= 180.0f;
    return (a == -180.0f) ? 180.0f : a;
}

/* USER CODE END 0 */

/**
  * @brief  The application entry point.
  * @retval int
  */
int main(void)
{

  /* USER CODE BEGIN 1 */
  /* USER CODE END 1 */

  /* MCU Configuration--------------------------------------------------------*/

  /* Reset of all peripherals, Initializes the Flash interface and the Systick. */
  HAL_Init();

  /* USER CODE BEGIN Init */

  /* USER CODE END Init */

  /* Configure the system clock */
  SystemClock_Config();

  /* USER CODE BEGIN SysInit */

  /* USER CODE END SysInit */

  /* Initialize all configured peripherals */
  MX_GPIO_Init();
  MX_ADC1_Init();
  MX_USART1_UART_Init();
  MX_I2C1_Init();
  /* USER CODE BEGIN 2 */
  BT_Init(&huart1);                 /* USART1 -> HC-05 (ajusta el baudrate) */
  BT_EnviarTexto("BT_OK\r\n");
  BT_Vaciar();
  HAL_Delay(500);

  FSR_Init();
  Alertas_Init();                   /* pines del vibrador y NeoPixel (+ autotest de arranque) */

  bno055_assignI2C(&hi2c1);
  bno_ok = bno_iniciar();
  if (!bno_ok) {
      bno_diagnostico();
  }

  uint32_t t_lectura = HAL_GetTick();
  uint32_t t_telemetria = HAL_GetTick();
  uint32_t t_bno = HAL_GetTick();
  uint32_t t_verif = HAL_GetTick();
  /* USER CODE END 2 */

  /* Infinite loop */
  /* USER CODE BEGIN WHILE */
  while (1)
  {
    /* USER CODE END WHILE */

    /* USER CODE BEGIN 3 */
    uint32_t ahora = HAL_GetTick();

    /* --- Comandos recibidos por Bluetooth --- */
    char cmd = BT_LeerComando();
    if (cmd == BT_CMD_TARA) {
        FSR_Tara();
        BT_EnviarTexto("TARA_OK\r\n");
    } else if (cmd == BT_CMD_SILENCIAR) {
        Alertas_AlternarSilencio();
        BT_EnviarTexto("SILENCIO_TOGGLE\r\n");
    } else if (cmd == BT_CMD_CERO) {
        /* La interfaz manda 'C' al pulsar "Cero de angulo": el firmware usa el mismo cero */
        if (bno_ok) {
            offset_pitch = (float)euler.z;
            Alertas_Reiniciar();
        }
    }

    /* --- Lectura de sensores y evaluacion de alertas --- */
    if ((ahora - t_lectura) >= PERIODO_LECTURA_MS) {
        t_lectura = ahora;

        ADC_Read_All(&hadc1, adc1_canales, adc1_codigo);
        fuerza_n = FSR_LeerFuerzaN(adc1_codigo[1]);

        if (bno_ok) {
            euler = bno055_getVectorEuler();   /* x=yaw, y=roll, z=pitch */

            /* Mismo criterio que la interfaz: solo PITCH respecto al cero, y fuerza en N */
            float angulo = normalizar_angulo((float)euler.z - offset_pitch);
            nivel = Alertas_Evaluar(angulo, fuerza_n);
        } else {
            Alertas_SinSensor();               /* BNO055 perdido: no se evalua con ceros falsos */
        }
    }

    /* Vigilancia: si el BNO055 deja de contestar o se reinicio (vuelve a modo CONFIG y entrega
     * ceros), se marca como perdido para recuperarlo y para avisar a la interfaz (campo BNO:0). */
    if (bno_ok && (ahora - t_verif) >= PERIODO_VERIF_BNO_MS) {
        t_verif = ahora;
        if (!bno_vivo()) {
            bno_ok = 0;
            memset(&euler, 0, sizeof(euler));
            t_bno = ahora - REINTENTO_BNO_MS;      /* primer reintento de inmediato */
            BT_EnviarTexto("BNO_PERDIDO\r\n");
        }
    }

    /* Si el BNO no esta listo, reintenta cada 2 s y repite el diagnostico
     * (asi lo ves aunque abras el terminal despues del arranque) */
    if (!bno_ok && (ahora - t_bno) >= REINTENTO_BNO_MS) {
        t_bno = ahora;
        HAL_I2C_DeInit(&hi2c1);        /* libera el bus I2C si quedo trabado */
        MX_I2C1_Init();
        if (HAL_I2C_IsDeviceReady(&hi2c1, BNO055_I2C_ADDR << 1, 2, 20) == HAL_OK && bno_iniciar()) {
            bno_ok = 1;
            t_verif = HAL_GetTick();
            BT_EnviarTexto("BNO_OK\r\n");
        } else {
            bno_diagnostico();
        }
    }

    /* NeoPixel (color/parpadeo) y vibrador con patron no bloqueante */
    Alertas_Actualizar();

    /* Saca bytes de la cola Bluetooth sin bloquear el lazo */
    BT_Servicio();

    /* --- Telemetria por Bluetooth --- */
    if ((ahora - t_telemetria) >= PERIODO_TELEMETRIA_MS) {
        t_telemetria = ahora;

        char sy[12], sr[12], sp[12], sf[14];
        fmt1(sy, sizeof(sy), (float)euler.x);
        fmt1(sr, sizeof(sr), (float)euler.y);
        fmt1(sp, sizeof(sp), (float)euler.z);
        fmt2(sf, sizeof(sf), fuerza_n);

        uint8_t s = 0, g = 0, a = 0, m = 0;
        if (bno_ok) {
            bno055_calibration_state_t cal = bno055_getCalibrationState();
            s = cal.sys; g = cal.gyro; a = cal.accel; m = cal.mag;
        }

        snprintf(buffer, sizeof(buffer),
                 "Yaw:%s,Roll:%s,Pitch:%s,FSR:%s,ADC:%u,NIVEL:%u,CAL:%u%u%u%u,BNO:%u",
                 sy, sr, sp, sf,
                 (unsigned)FSR_ObtenerPromedioADC(), (unsigned)nivel,
                 s, g, a, m, (unsigned)bno_ok);

        /* Suma de verificacion: XOR de todos los caracteres, en hexadecimal tras '*'.
         * Ej.: Yaw:1.0,...,CAL:3320*5A   La interfaz descarta las lineas que no cuadran. */
        uint8_t chk = 0;
        size_t len = strlen(buffer);
        for (size_t i = 0; i < len; i++) chk ^= (uint8_t)buffer[i];
        snprintf(buffer + len, sizeof(buffer) - len, "*%02X\r\n", (unsigned)chk);
        BT_EnviarTexto(buffer);
    }
  }

  /* USER CODE END 3 */
}

/**
  * @brief System Clock Configuration
  * @retval None
  */
void SystemClock_Config(void)
{
  RCC_OscInitTypeDef RCC_OscInitStruct = {0};
  RCC_ClkInitTypeDef RCC_ClkInitStruct = {0};

  /** Configure the main internal regulator output voltage
  */
  __HAL_RCC_PWR_CLK_ENABLE();
  __HAL_PWR_VOLTAGESCALING_CONFIG(PWR_REGULATOR_VOLTAGE_SCALE1);

  /** Initializes the RCC Oscillators according to the specified parameters
  * in the RCC_OscInitTypeDef structure.
  */
  RCC_OscInitStruct.OscillatorType = RCC_OSCILLATORTYPE_HSI;
  RCC_OscInitStruct.HSIState = RCC_HSI_ON;
  RCC_OscInitStruct.HSICalibrationValue = RCC_HSICALIBRATION_DEFAULT;
  RCC_OscInitStruct.PLL.PLLState = RCC_PLL_NONE;
  if (HAL_RCC_OscConfig(&RCC_OscInitStruct) != HAL_OK)
  {
    Error_Handler();
  }

  /** Initializes the CPU, AHB and APB buses clocks
  */
  RCC_ClkInitStruct.ClockType = RCC_CLOCKTYPE_HCLK|RCC_CLOCKTYPE_SYSCLK
                              |RCC_CLOCKTYPE_PCLK1|RCC_CLOCKTYPE_PCLK2;
  RCC_ClkInitStruct.SYSCLKSource = RCC_SYSCLKSOURCE_HSI;
  RCC_ClkInitStruct.AHBCLKDivider = RCC_SYSCLK_DIV1;
  RCC_ClkInitStruct.APB1CLKDivider = RCC_HCLK_DIV1;
  RCC_ClkInitStruct.APB2CLKDivider = RCC_HCLK_DIV1;

  if (HAL_RCC_ClockConfig(&RCC_ClkInitStruct, FLASH_LATENCY_0) != HAL_OK)
  {
    Error_Handler();
  }
}

/**
  * @brief ADC1 Initialization Function
  * @param None
  * @retval None
  */
static void MX_ADC1_Init(void)
{

  /* USER CODE BEGIN ADC1_Init 0 */

  /* USER CODE END ADC1_Init 0 */

  ADC_ChannelConfTypeDef sConfig = {0};

  /* USER CODE BEGIN ADC1_Init 1 */

  /* USER CODE END ADC1_Init 1 */

  /** Configure the global features of the ADC (Clock, Resolution, Data Alignment and number of conversion)
  */
  hadc1.Instance = ADC1;
  hadc1.Init.ClockPrescaler = ADC_CLOCK_SYNC_PCLK_DIV2;
  hadc1.Init.Resolution = ADC_RESOLUTION_12B;
  hadc1.Init.ScanConvMode = ENABLE;
  hadc1.Init.ContinuousConvMode = DISABLE;
  hadc1.Init.DiscontinuousConvMode = DISABLE;
  hadc1.Init.ExternalTrigConvEdge = ADC_EXTERNALTRIGCONVEDGE_NONE;
  hadc1.Init.ExternalTrigConv = ADC_SOFTWARE_START;
  hadc1.Init.DataAlign = ADC_DATAALIGN_RIGHT;
  hadc1.Init.NbrOfConversion = 3;
  hadc1.Init.DMAContinuousRequests = DISABLE;
  hadc1.Init.EOCSelection = ADC_EOC_SINGLE_CONV;
  if (HAL_ADC_Init(&hadc1) != HAL_OK)
  {
    Error_Handler();
  }

  /** Configure for the selected ADC regular channel its corresponding rank in the sequencer and its sample time.
  */
  sConfig.Channel = ADC_CHANNEL_5;
  sConfig.Rank = 1;
  sConfig.SamplingTime = ADC_SAMPLETIME_480CYCLES;
  if (HAL_ADC_ConfigChannel(&hadc1, &sConfig) != HAL_OK)
  {
    Error_Handler();
  }

  /** Configure for the selected ADC regular channel its corresponding rank in the sequencer and its sample time.
  */
  sConfig.Channel = ADC_CHANNEL_6;
  sConfig.Rank = 2;
  if (HAL_ADC_ConfigChannel(&hadc1, &sConfig) != HAL_OK)
  {
    Error_Handler();
  }

  /** Configure for the selected ADC regular channel its corresponding rank in the sequencer and its sample time.
  */
  sConfig.Channel = ADC_CHANNEL_7;
  sConfig.Rank = 3;
  if (HAL_ADC_ConfigChannel(&hadc1, &sConfig) != HAL_OK)
  {
    Error_Handler();
  }
  /* USER CODE BEGIN ADC1_Init 2 */

  /* USER CODE END ADC1_Init 2 */

}

/**
  * @brief I2C1 Initialization Function
  * @param None
  * @retval None
  */
static void MX_I2C1_Init(void)
{

  /* USER CODE BEGIN I2C1_Init 0 */

  /* USER CODE END I2C1_Init 0 */

  /* USER CODE BEGIN I2C1_Init 1 */

  /* USER CODE END I2C1_Init 1 */
  hi2c1.Instance = I2C1;
  hi2c1.Init.ClockSpeed = 100000;
  hi2c1.Init.DutyCycle = I2C_DUTYCYCLE_2;
  hi2c1.Init.OwnAddress1 = 0;
  hi2c1.Init.AddressingMode = I2C_ADDRESSINGMODE_7BIT;
  hi2c1.Init.DualAddressMode = I2C_DUALADDRESS_DISABLE;
  hi2c1.Init.OwnAddress2 = 0;
  hi2c1.Init.GeneralCallMode = I2C_GENERALCALL_DISABLE;
  hi2c1.Init.NoStretchMode = I2C_NOSTRETCH_DISABLE;
  if (HAL_I2C_Init(&hi2c1) != HAL_OK)
  {
    Error_Handler();
  }
  /* USER CODE BEGIN I2C1_Init 2 */

  /* USER CODE END I2C1_Init 2 */

}

/**
  * @brief USART1 Initialization Function
  * @param None
  * @retval None
  */
static void MX_USART1_UART_Init(void)
{

  /* USER CODE BEGIN USART1_Init 0 */

  /* USER CODE END USART1_Init 0 */

  /* USER CODE BEGIN USART1_Init 1 */

  /* USER CODE END USART1_Init 1 */
  huart1.Instance = USART1;
  huart1.Init.BaudRate = 115200;
  huart1.Init.WordLength = UART_WORDLENGTH_8B;
  huart1.Init.StopBits = UART_STOPBITS_1;
  huart1.Init.Parity = UART_PARITY_NONE;
  huart1.Init.Mode = UART_MODE_TX_RX;
  huart1.Init.HwFlowCtl = UART_HWCONTROL_NONE;
  huart1.Init.OverSampling = UART_OVERSAMPLING_16;
  if (HAL_UART_Init(&huart1) != HAL_OK)
  {
    Error_Handler();
  }
  /* USER CODE BEGIN USART1_Init 2 */

  /* USER CODE END USART1_Init 2 */

}

/**
  * @brief GPIO Initialization Function
  * @param None
  * @retval None
  */
static void MX_GPIO_Init(void)
{
  /* USER CODE BEGIN MX_GPIO_Init_1 */

  /* USER CODE END MX_GPIO_Init_1 */

  /* GPIO Ports Clock Enable */
  __HAL_RCC_GPIOA_CLK_ENABLE();
  __HAL_RCC_GPIOB_CLK_ENABLE();

  /* USER CODE BEGIN MX_GPIO_Init_2 */

  /* USER CODE END MX_GPIO_Init_2 */
}

/* USER CODE BEGIN 4 */


/* USER CODE END 4 */

/**
  * @brief  This function is executed in case of error occurrence.
  * @retval None
  */
void Error_Handler(void)
{
  /* USER CODE BEGIN Error_Handler_Debug */
  /* User can add his own implementation to report the HAL error return state */
  __disable_irq();
  while (1)
  {
  }
  /* USER CODE END Error_Handler_Debug */
}
#ifdef USE_FULL_ASSERT
/**
  * @brief  Reports the name of the source file and the source line number
  *         where the assert_param error has occurred.
  * @param  file: pointer to the source file name
  * @param  line: assert_param error line source number
  * @retval None
  */
void assert_failed(uint8_t *file, uint32_t line)
{
  /* USER CODE BEGIN 6 */
  /* User can add his own implementation to report the file name and line number,
     ex: printf("Wrong parameters value: file %s on line %d\r\n", file, line) */
  /* USER CODE END 6 */
}
#endif /* USE_FULL_ASSERT */