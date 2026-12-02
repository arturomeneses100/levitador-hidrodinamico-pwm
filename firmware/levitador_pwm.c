/*
 * ============================================================================
 *  LEVITADOR HIDRODINAMICO v2 - CONTROL PWM DE POTENCIA
 * ============================================================================
 *  Microcontrolador : PIC18F4550, cristal de 20 MHz
 *  Compilador       : CCS PIC C Compiler (PCH) v5.x
 *  Autor            : Arturo Elfego Meneses Flores - DUAL ARD / UTHH
 *
 *  Que hace este firmware
 *  ----------------------
 *  - Recibe por UART una REFERENCIA DE POTENCIA (PWM objetivo 0..1023, o un
 *    voltaje objetivo si hay sensor) y la aplica a la bomba con RAMPAS:
 *    el PWM aplicado avanza hacia el objetivo "rampa_sub" cuentas (subida) o
 *    "rampa_baj" cuentas (bajada) cada "rampa_t" milisegundos.
 *  - No sabe si hay camara: la aplicacion de PC (modalidad A sin camara o
 *    modalidad B con camara) le habla con el mismo protocolo.
 *  - Etapa de potencia recomendada: PWM filtrado (RC) inyectado en el pin FB
 *    de un convertidor buck XL4016 -> la bomba recibe DC regulada.
 *    Con "invertir = 1" (por defecto) mas PWM => mas voltaje.
 *  - Protecciones: perdida de enlace, sobrevoltaje, sobrecorriente, boton de
 *    paro. Ante cualquier falla: PWM a minimo y MOSFET de habilitacion OFF.
 *  - Todos los parametros se cambian por serie (sin recompilar).
 *
 *  Conexiones
 *  ----------
 *   RC2/CCP1 -> PWM -> filtro RC -> FB del buck  (o compuerta MOSFET en modo directo)
 *   RC0      -> EN_BOMBA: compuerta del MOSFET de habilitacion (10k a GND)
 *   RA0/AN0  <- voltaje de salida via divisor 33k/10k (opcional, recomendado)
 *   RA1/AN1  <- corriente via ACS712-5A (opcional)
 *   RC6/TX, RC7/RX <-> adaptador USB-serial (115200 8N1)
 *   RB0/INT0 <- boton de paro a GND (pull-up interno)
 *   RD0 LED verde (vivo) , RD1 LED rojo (paro / falla)
 *
 *  Protocolo: docs/protocolo.md
 * ============================================================================
 */

#ifdef HOST_TEST
   #include "ccs_host.h"            // solo para pruebas en PC (gcc)
#else
   #include <18F4550.h>
   #device ADC=10
   #device PASS_STRINGS=IN_RAM          // permite pasar textos literales a funciones
   #fuses HS, CPUDIV1, NOWDT, NOPROTECT, NOLVP, NODEBUG, NOPBADEN, MCLR, PUT, NOBROWNOUT, NOVREGEN
   #use delay(clock=20MHz)
   #use rs232(baud=115200, UART1, bits=8, parity=N, stream=PC, errors)
   #include <stdlib.h>
#endif

#define VERSION_FW     "2.0"

// ---------------------------------------------------------------------------
//  Pines
// ---------------------------------------------------------------------------
#define EN_BOMBA     PIN_C0
#define LED_VIVO     PIN_D0
#define LED_FALLA    PIN_D1

#define PWM_MAX_HW   1023

// ---------------------------------------------------------------------------
//  Estados y codigos de error
// ---------------------------------------------------------------------------
#define EST_PARO     0      // bomba apagada; se arma con "AR"
#define EST_ACTIVO   1      // aplicando potencia con rampas
#define EST_FALLA    2      // falla enclavada; bomba apagada; "AR" la limpia

#define ERR_NINGUNO        0
#define ERR_SIN_ENLACE     1
#define ERR_SOBREVOLTAJE   2
#define ERR_SOBRECORRIENTE 3
#define ERR_PARO_BOTON     4
#define ERR_PARO_PC        5

// Respuestas ER,<codigo>,<cmd>
#define ER_DESCONOCIDO  1
#define ER_CHECKSUM     2
#define ER_NO_PERMITIDO 3

// ---------------------------------------------------------------------------
//  Parametros (todos modificables por serie)
// ---------------------------------------------------------------------------
signed int16  rampa_sub   = 2;      // RU: cuentas por paso al subir
signed int16  rampa_baj   = 4;      // RD: cuentas por paso al bajar
signed int16  rampa_t     = 20;     // RT: ms entre pasos de rampa
signed int16  pwm_max     = 1023;   // LX: limite superior del PWM (potencia)
signed int16  pwm_arranque= 0;      // LN: al arrancar desde 0 salta a este valor
int1          invertir    = 1;      // IV: 1 = etapa buck por FB (mas PWM -> mas V)
unsigned int8 frec        = 0;      // FQ: 0=19.5 kHz, 1=4.88 kHz, 2=1.22 kHz
signed int16  t_enlace    = 500;    // TO: ms sin mensajes -> falla
signed int16  t_telem     = 100;    // TP: periodo de telemetria [ms]
unsigned int8 modo_pot    = 0;      // MD: 0 = PWM con rampa, 1 = lazo de voltaje
float         kv          = 2.0;    // KV: lazo V [cuentas PWM por volt de error por paso]
int1          sensor_v    = 0;      // SV: hay divisor de voltaje en AN0
signed int16  ratio_v     = 4300;   // RV: relacion del divisor x1000 (33k/10k -> 4300)
signed int16  v_max_mv    = 15500;  // VX: sobrevoltaje [mV] (solo con sensor)
int1          sensor_i    = 0;      // SI: hay ACS712 en AN1
signed int16  i_offset    = 512;    // IO: cuentas ADC a 0 A
signed int16  i_sens      = 185;    // IS: mV por A (ACS712-5A = 185)
signed int16  i_max_ma    = 2500;   // IX: sobrecorriente [mA] (solo con sensor)
int1          cal_etapa   = 0;      // CE: 1 = calibrar etapa (bomba deshabilitada)

// ---------------------------------------------------------------------------
//  Variables de trabajo
// ---------------------------------------------------------------------------
unsigned int8 estado   = EST_PARO;
unsigned int8 error    = ERR_NINGUNO;
signed int16  pwm_obj  = 0;          // PW: objetivo de potencia
signed int16  pwm_apl  = 0;          // aplicado (sale de la rampa)
float         pwm_obj_f = 0.0;       // objetivo con decimales (lazo V)
signed int16  v_obj_mv = 0;          // VT: voltaje objetivo (lazo V)
signed int16  h_obj_mm = 0;          // HT: altura objetivo (solo informativa)
signed int32  v_med_mv = -1;         // voltaje medido (-1 = sin sensor)
signed int32  i_med_ma = -1;         // corriente medida (-1 = sin sensor)
signed int32  adc_v_f  = 0;          // filtros IIR x16
signed int32  adc_i_f  = 0;
int1          adc_listo = 0;
unsigned int8 cnt_sobre_v = 0;
unsigned int8 cnt_sobre_i = 0;
int1          en_bomba = 0;

unsigned int32 t_ult_msg   = 0;
unsigned int32 t_ult_rampa = 0;
unsigned int32 t_ult_telem = 0;
unsigned int32 t_ult_adc   = 0;
unsigned int32 t_led       = 0;

// ---------------------------------------------------------------------------
//  Base de tiempo 1 ms (Timer1)
// ---------------------------------------------------------------------------
#define T1_RECARGA (65536 - 5000 + 8)
unsigned int32 ms_ticks = 0;

#ifndef HOST_TEST
#int_timer1
#endif
void isr_timer1(void) {
   set_timer1(get_timer1() + T1_RECARGA);
   ms_ticks++;
}

unsigned int32 millis(void) {
   unsigned int32 t;
   disable_interrupts(INT_TIMER1);
   t = ms_ticks;
   enable_interrupts(INT_TIMER1);
   return t;
}

// ---------------------------------------------------------------------------
//  UART: buffer circular por interrupcion
// ---------------------------------------------------------------------------
#define RX_TAM 64
char rx_buf[RX_TAM];
unsigned int8 rx_ent = 0, rx_sal = 0;

#ifndef HOST_TEST
#int_rda
#endif
void isr_rda(void) {
   char c;
   unsigned int8 sig;
   c = fgetc(PC);
   sig = (rx_ent + 1) & (RX_TAM - 1);
   if (sig != rx_sal) {
      rx_buf[rx_ent] = c;
      rx_ent = sig;
   }
}

int1 rx_disponible(void) {
   return (rx_ent != rx_sal);
}

char rx_leer(void) {
   char c;
   disable_interrupts(INT_RDA);
   c = rx_buf[rx_sal];
   rx_sal = (rx_sal + 1) & (RX_TAM - 1);
   enable_interrupts(INT_RDA);
   return c;
}

// ---------------------------------------------------------------------------
//  Boton de paro (INT0)
// ---------------------------------------------------------------------------
int1 flag_boton = 0;

#ifndef HOST_TEST
#int_ext
#endif
void isr_ext(void) {
   flag_boton = 1;
}

// ---------------------------------------------------------------------------
//  Transmision con checksum:  <texto>*HH\r\n   (HH = XOR de los caracteres)
// ---------------------------------------------------------------------------
char tx_buf[96];

unsigned int8 hex_dig(unsigned int8 v) {
   v &= 0x0F;
   if (v < 10) return '0' + v;
   return 'A' + v - 10;
}

void tx_enviar(void) {
   unsigned int8 i, cs;
   cs = 0;
   i = 0;
   while (tx_buf[i] != 0) {
      cs ^= tx_buf[i];
      i++;
   }
   fprintf(PC, "%s*%c%c\r\n", tx_buf, hex_dig(cs >> 4), hex_dig(cs));
}

void enviar_ok(char c0, char c1, signed int32 valor) {
   sprintf(tx_buf, "OK,%c%c,%Ld", c0, c1, valor);
   tx_enviar();
}

void enviar_er(unsigned int8 cod, char c0, char c1) {
   sprintf(tx_buf, "ER,%u,%c%c", cod, c0, c1);
   tx_enviar();
}

void enviar_evento(char *txt) {
   sprintf(tx_buf, "E,%s", txt);
   tx_enviar();
}

void enviar_telemetria(void) {
   sprintf(tx_buf, "T,%u,%u,%Ld,%Ld,%Ld,%Ld,%Ld,%u,%Ld,%u",
           estado, error, (signed int32)pwm_obj, (signed int32)pwm_apl,
           v_med_mv, i_med_ma, (signed int32)h_obj_mm, modo_pot,
           (signed int32)v_obj_mv, (unsigned int8)en_bomba);
   tx_enviar();
   t_ult_telem = millis();
}

void enviar_config(void) {
   sprintf(tx_buf, "C,%Ld,%Ld,%Ld,%Ld,%Ld,%u,%u,%Ld,%Ld,%u,%5.3f",
           (signed int32)rampa_sub, (signed int32)rampa_baj, (signed int32)rampa_t,
           (signed int32)pwm_max, (signed int32)pwm_arranque, (unsigned int8)invertir,
           frec, (signed int32)t_enlace, (signed int32)t_telem, modo_pot, kv);
   tx_enviar();
   sprintf(tx_buf, "S,%u,%Ld,%Ld,%u,%Ld,%Ld,%Ld,%u",
           (unsigned int8)sensor_v, (signed int32)ratio_v, (signed int32)v_max_mv,
           (unsigned int8)sensor_i, (signed int32)i_offset, (signed int32)i_sens,
           (signed int32)i_max_ma, (unsigned int8)cal_etapa);
   tx_enviar();
}

// ---------------------------------------------------------------------------
//  Salida de potencia
// ---------------------------------------------------------------------------
void configurar_frecuencia(void) {
   if (frec == 2)      setup_timer_2(T2_DIV_BY_16, 255, 1);
   else if (frec == 1) setup_timer_2(T2_DIV_BY_4, 255, 1);
   else                setup_timer_2(T2_DIV_BY_1, 255, 1);
}

// Escribe el PWM aplicado al hardware y el pin de habilitacion
void actualizar_salida(void) {
   signed int16 hw;
   if (pwm_apl < 0) pwm_apl = 0;
   if (pwm_apl > PWM_MAX_HW) pwm_apl = PWM_MAX_HW;

   en_bomba = (estado == EST_ACTIVO && pwm_apl > 0 && !cal_etapa);

   if (invertir) hw = PWM_MAX_HW - pwm_apl;   // buck por FB: duty alto = V bajo
   else          hw = pwm_apl;
   set_pwm1_duty((unsigned int16)hw);

   if (en_bomba) output_high(EN_BOMBA);
   else          output_low(EN_BOMBA);
}

void apagar_todo(void) {
   pwm_apl = 0;
   pwm_obj = 0;
   pwm_obj_f = 0.0;
   v_obj_mv = 0;
   actualizar_salida();
}

void ir_a_falla(unsigned int8 cod) {
   estado = EST_FALLA;
   error = cod;
   apagar_todo();
   switch (cod) {
      case ERR_SIN_ENLACE:     enviar_evento("FALLA_SIN_ENLACE"); break;
      case ERR_SOBREVOLTAJE:   enviar_evento("FALLA_SOBREVOLTAJE"); break;
      case ERR_SOBRECORRIENTE: enviar_evento("FALLA_SOBRECORRIENTE"); break;
      default: break;
   }
   enviar_telemetria();
}

void ir_a_paro(unsigned int8 cod) {
   estado = EST_PARO;
   error = cod;
   apagar_todo();
   enviar_telemetria();
}

// ---------------------------------------------------------------------------
//  Rampa: un paso cada rampa_t ms
// ---------------------------------------------------------------------------
void paso_rampa(void) {
   float dv;
   signed int16 obj;

   if (estado != EST_ACTIVO) {
      pwm_apl = 0;
      actualizar_salida();
      return;
   }

   // Lazo de voltaje (opcional): corrige el objetivo con el voltaje medido
   if (modo_pot == 1 && sensor_v && adc_listo) {
      if (v_obj_mv <= 0) {
         pwm_obj_f = 0.0;
      } else {
         dv = (float)((signed int32)v_obj_mv - v_med_mv) / 1000.0;   // volts
         pwm_obj_f = pwm_obj_f + kv * dv;
         if (pwm_obj_f < 0.0) pwm_obj_f = 0.0;
         if (pwm_obj_f > (float)pwm_max) pwm_obj_f = (float)pwm_max;
      }
      pwm_obj = (signed int16)pwm_obj_f;
   }

   obj = pwm_obj;
   if (obj > pwm_max) obj = pwm_max;
   if (obj < 0) obj = 0;

   if (pwm_apl < obj) {
      if (pwm_apl == 0 && pwm_arranque > 0) {
         pwm_apl = pwm_arranque;              // salto al umbral de arranque
         if (pwm_apl > obj) pwm_apl = obj;
      } else {
         pwm_apl = pwm_apl + rampa_sub;
         if (pwm_apl > obj) pwm_apl = obj;
      }
   } else if (pwm_apl > obj) {
      pwm_apl = pwm_apl - rampa_baj;
      if (pwm_apl < obj) pwm_apl = obj;
      if (obj == 0 && pwm_apl < pwm_arranque) pwm_apl = 0;
   }
   actualizar_salida();
}

// ---------------------------------------------------------------------------
//  Mediciones (cada 10 ms)
// ---------------------------------------------------------------------------
void medir(void) {
   signed int32 a, mv;

   if (sensor_v) {
      set_adc_channel(0);
      delay_us(20);
      a = (signed int32)read_adc();
      if (!adc_listo) adc_v_f = a * 16;
      else            adc_v_f = adc_v_f + a - adc_v_f / 16;      // IIR, constante ~16 muestras
      // mV = adc * 5000/1023 * ratio/1000
      mv = (adc_v_f / 16) * 5000 / 1023;
      v_med_mv = mv * ratio_v / 1000;
   } else {
      v_med_mv = -1;
   }

   if (sensor_i) {
      set_adc_channel(1);
      delay_us(20);
      a = (signed int32)read_adc();
      if (!adc_listo) adc_i_f = a * 16;
      else            adc_i_f = adc_i_f + a - adc_i_f / 16;
      mv = ((adc_i_f / 16) - i_offset) * 5000 / 1023;       // mV respecto a 0 A
      i_med_ma = mv * 1000 / i_sens;
      if (i_med_ma < 0) i_med_ma = -i_med_ma;
   } else {
      i_med_ma = -1;
   }
   adc_listo = 1;

   // Protecciones (3 lecturas seguidas = 30 ms)
   if (estado == EST_ACTIVO) {
      if (sensor_v && v_med_mv > v_max_mv) {
         if (++cnt_sobre_v >= 3) ir_a_falla(ERR_SOBREVOLTAJE);
      } else {
         cnt_sobre_v = 0;
      }
      if (estado == EST_ACTIVO && sensor_i && i_med_ma > i_max_ma) {
         if (++cnt_sobre_i >= 3) ir_a_falla(ERR_SOBRECORRIENTE);
      } else {
         cnt_sobre_i = 0;
      }
   }
}

// ---------------------------------------------------------------------------
//  Interprete de comandos.  Formato:  XXvalor[*HH]   ej. "PW600*3A"
// ---------------------------------------------------------------------------
unsigned int8 hex_val(char c) {
   if (c >= '0' && c <= '9') return c - '0';
   if (c >= 'A' && c <= 'F') return c - 'A' + 10;
   if (c >= 'a' && c <= 'f') return c - 'a' + 10;
   return 255;
}

signed int32 limitar(signed int32 v, signed int32 vmin, signed int32 vmax) {
   if (v < vmin) return vmin;
   if (v > vmax) return vmax;
   return v;
}

void procesar_linea(char *s) {
   unsigned int8 i, cs, h1, h2;
   char c0, c1;
   char *arg;
   signed int32 n;
   int1 ok;

   // --- checksum opcional ---
   cs = 0;
   i = 0;
   while (s[i] != 0 && s[i] != '*') {
      cs ^= s[i];
      i++;
   }
   if (s[i] == '*') {
      h1 = hex_val(s[i + 1]);
      h2 = hex_val(s[i + 2]);
      s[i] = 0;
      if (h1 == 255 || h2 == 255 || ((h1 << 4) | h2) != cs) {
         enviar_er(ER_CHECKSUM, s[0], s[1]);
         return;
      }
   }

   t_ult_msg = millis();             // cualquier linea valida refresca el enlace

   c0 = s[0];
   c1 = s[1];
   if (c0 == 0 || c1 == 0) return;
   arg = s + 2;
   n = atoi32(arg);
   ok = 1;

   if (c0 == 'K' && c1 == 'A') return;                       // latido

   else if (c0 == 'A' && c1 == 'R') {                        // armar
      estado = EST_ACTIVO;
      error = ERR_NINGUNO;
      cnt_sobre_v = 0;
      cnt_sobre_i = 0;
      pwm_obj = 0;
      pwm_obj_f = 0.0;
      v_obj_mv = 0;
      pwm_apl = 0;
      actualizar_salida();
      n = 1;
   }
   else if (c0 == 'P' && c1 == 'A') {                        // paro inmediato
      ir_a_paro(ERR_PARO_PC);
      n = 0;
   }
   else if (c0 == 'D' && c1 == 'E') {                        // detener con rampa
      pwm_obj = 0;
      pwm_obj_f = 0.0;
      v_obj_mv = 0;
      n = 0;
   }
   else if (c0 == 'P' && c1 == 'W') {                        // PWM objetivo
      n = limitar(n, 0, pwm_max);
      if (estado != EST_ACTIVO) {
         enviar_er(ER_NO_PERMITIDO, c0, c1);
         return;
      }
      pwm_obj = (signed int16)n;
      pwm_obj_f = (float)n;          // en lazo V sirve como punto de partida
   }
   else if (c0 == 'V' && c1 == 'T') {                        // voltaje objetivo
      n = limitar(n, 0, v_max_mv);
      if (estado != EST_ACTIVO) {
         enviar_er(ER_NO_PERMITIDO, c0, c1);
         return;
      }
      v_obj_mv = (signed int16)n;
      if (n == 0) { pwm_obj = 0; pwm_obj_f = 0.0; }
   }
   else if (c0 == 'H' && c1 == 'T') { n = limitar(n, 0, 2000);  h_obj_mm = (signed int16)n; }
   else if (c0 == 'R' && c1 == 'U') { n = limitar(n, 1, 1023);  rampa_sub = (signed int16)n; }
   else if (c0 == 'R' && c1 == 'D') { n = limitar(n, 1, 1023);  rampa_baj = (signed int16)n; }
   else if (c0 == 'R' && c1 == 'T') { n = limitar(n, 5, 1000);  rampa_t = (signed int16)n; }
   else if (c0 == 'L' && c1 == 'X') { n = limitar(n, 0, 1023);  pwm_max = (signed int16)n;
                                      if (pwm_obj > pwm_max) pwm_obj = pwm_max; }
   else if (c0 == 'L' && c1 == 'N') { n = limitar(n, 0, 1023);  pwm_arranque = (signed int16)n; }
   else if (c0 == 'I' && c1 == 'V') {
      if (estado == EST_ACTIVO) { enviar_er(ER_NO_PERMITIDO, c0, c1); return; }
      n = limitar(n, 0, 1); invertir = (int1)n; actualizar_salida();
   }
   else if (c0 == 'F' && c1 == 'Q') {
      if (estado == EST_ACTIVO) { enviar_er(ER_NO_PERMITIDO, c0, c1); return; }
      n = limitar(n, 0, 2); frec = (unsigned int8)n; configurar_frecuencia();
   }
   else if (c0 == 'T' && c1 == 'O') { n = limitar(n, 100, 5000); t_enlace = (signed int16)n; }
   else if (c0 == 'T' && c1 == 'P') { n = limitar(n, 20, 2000);  t_telem = (signed int16)n; }
   else if (c0 == 'M' && c1 == 'D') {
      n = limitar(n, 0, 1);
      if (n == 1 && !sensor_v) { enviar_er(ER_NO_PERMITIDO, c0, c1); return; }
      modo_pot = (unsigned int8)n;
      pwm_obj_f = (float)pwm_obj;
   }
   else if (c0 == 'K' && c1 == 'V') {
      kv = atof(arg);
      if (kv < 0.0) kv = 0.0;
      if (kv > 50.0) kv = 50.0;
      n = (signed int32)(kv * 1000.0);
   }
   else if (c0 == 'S' && c1 == 'V') {
      n = limitar(n, 0, 1); sensor_v = (int1)n; adc_listo = 0;
      if (!sensor_v) { modo_pot = 0; v_med_mv = -1; }
   }
   else if (c0 == 'R' && c1 == 'V') { n = limitar(n, 1000, 20000); ratio_v = (signed int16)n; }
   else if (c0 == 'V' && c1 == 'X') { n = limitar(n, 1000, 30000); v_max_mv = (signed int16)n; }
   else if (c0 == 'S' && c1 == 'I') {
      n = limitar(n, 0, 1); sensor_i = (int1)n; adc_listo = 0;
      if (!sensor_i) i_med_ma = -1;
   }
   else if (c0 == 'I' && c1 == 'O') { n = limitar(n, 0, 1023);  i_offset = (signed int16)n; }
   else if (c0 == 'I' && c1 == 'S') { n = limitar(n, 10, 2000); i_sens = (signed int16)n; }
   else if (c0 == 'I' && c1 == 'X') { n = limitar(n, 100, 10000); i_max_ma = (signed int16)n; }
   else if (c0 == 'C' && c1 == 'E') {
      n = limitar(n, 0, 1); cal_etapa = (int1)n; actualizar_salida();
   }
   else if (c0 == 'C' && c1 == 'F') { enviar_config(); return; }
   else if (c0 == 'S' && c1 == 'T') { enviar_telemetria(); return; }
   else if (c0 == 'I' && c1 == 'D') {
      sprintf(tx_buf, "I,LEVITADOR-PWM,%s", VERSION_FW);
      tx_enviar();
      return;
   }
   else ok = 0;

   if (ok) enviar_ok(c0, c1, n);
   else    enviar_er(ER_DESCONOCIDO, c0, c1);
}

// ---------------------------------------------------------------------------
//  Programa principal
// ---------------------------------------------------------------------------
void main(void) {
   char linea[32];
   unsigned int8 n = 0;
   char c;
   unsigned int32 ahora;
   unsigned int16 periodo_led;

   output_low(EN_BOMBA);             // lo primero: bomba deshabilitada
   output_low(LED_VIVO);
   output_high(LED_FALLA);

   setup_adc_ports(AN0_TO_AN1);
   setup_adc(ADC_CLOCK_DIV_32);
   setup_comparator(NC_NC_NC_NC);

   output_low(PIN_C2);
   configurar_frecuencia();
   setup_ccp1(CCP_PWM);
   actualizar_salida();              // con invertir=1 deja el buck al minimo

   setup_timer_1(T1_INTERNAL | T1_DIV_BY_1);
   set_timer1(T1_RECARGA);
   port_b_pullups(TRUE);
   ext_int_edge(H_TO_L);

   enable_interrupts(INT_TIMER1);
   enable_interrupts(INT_RDA);
   enable_interrupts(INT_EXT);
   enable_interrupts(GLOBAL);

   delay_ms(100);
   sprintf(tx_buf, "I,LEVITADOR-PWM,%s", VERSION_FW);
   tx_enviar();
   enviar_config();

   while (TRUE) {
#ifdef HOST_TEST
      host_poll();
#endif
      // --- 1. Comandos ----------------------------------------------------
      while (rx_disponible()) {
         c = rx_leer();
         if (c == '\n' || c == '\r') {
            if (n > 0) {
               linea[n] = 0;
               procesar_linea(linea);
               n = 0;
            }
         } else if (n < sizeof(linea) - 1) {
            linea[n++] = c;
         } else {
            n = 0;
         }
      }

      ahora = millis();

      // --- 2. Boton de paro ------------------------------------------------
      if (flag_boton) {
         flag_boton = 0;
         ir_a_paro(ERR_PARO_BOTON);
         enviar_evento("PARO_BOTON");
      }

      // --- 3. Watchdog de enlace ---------------------------------------
      if (estado == EST_ACTIVO && (ahora - t_ult_msg) > (unsigned int32)t_enlace) {
         ir_a_falla(ERR_SIN_ENLACE);
      }

      // --- 4. Mediciones cada 10 ms -------------------------------------
      if ((ahora - t_ult_adc) >= 10) {
         t_ult_adc = ahora;
         medir();
      }

      // --- 5. Rampa ------------------------------------------------------
      if ((ahora - t_ult_rampa) >= (unsigned int32)rampa_t) {
         t_ult_rampa = ahora;
         paso_rampa();
      }

      // --- 6. Telemetria -------------------------------------------------
      if ((ahora - t_ult_telem) >= (unsigned int32)t_telem) {
         enviar_telemetria();
      }

      // --- 7. LEDs ---------------------------------------------------------
      periodo_led = (estado == EST_ACTIVO) ? 100 : 500;
      if ((ahora - t_led) >= periodo_led) {
         t_led = ahora;
         output_toggle(LED_VIVO);
      }
      if (estado == EST_ACTIVO) output_low(LED_FALLA);
      else                      output_high(LED_FALLA);
   }
}
