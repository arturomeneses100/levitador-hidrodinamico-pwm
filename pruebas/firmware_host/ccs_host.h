/*
 * ccs_host.h - Permite compilar firmware/levitador_pwm.c con gcc en la PC
 * para probar el protocolo, las rampas y las protecciones desde Python.
 * NO se usa en el PIC.  Ver pruebas/firmware_host/README.md
 *
 *  - stdin/stdout = UART (no bloqueante)
 *  - el byte 0x01 recibido simula el boton de paro (INT0)
 *  - el ADC devuelve el voltaje de un buck XL4016 modelado con las
 *    resistencias de docs/etapa_potencia.md
 *  - por stderr se reporta "HW,<duty>,<en>" cuando cambia la salida
 */
#ifndef CCS_HOST_H
#define CCS_HOST_H
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdarg.h>
#include <fcntl.h>
#include <unistd.h>
#include <time.h>

#define int1  unsigned char
#define int8  char
#define int16 short
#define int32 int
#define TRUE 1
#define FALSE 0

#define PIN_C0 10
#define PIN_C2 12
#define PIN_D0 20
#define PIN_D1 21
#define T2_DIV_BY_1 1
#define T2_DIV_BY_4 4
#define T2_DIV_BY_16 16
#define T1_INTERNAL 1
#define T1_DIV_BY_1 0
#define CCP_PWM 1
#define AN0_TO_AN1 1
#define ADC_CLOCK_DIV_32 1
#define NC_NC_NC_NC 0
#define H_TO_L 0
#define INT_TIMER1 1
#define INT_RDA 2
#define INT_EXT 3
#define GLOBAL 4
#define PC 0

static int host_duty = -1, host_en = 0, host_canal = 0, host_div = 1;
static int host_duty_prev = -2, host_en_prev = -1;
static struct timespec host_t0;

static void host_reportar(void) {
   if (host_duty != host_duty_prev || host_en != host_en_prev) {
      fprintf(stderr, "HW,%d,%d,%d\n", host_duty, host_en, host_div);
      fflush(stderr);
      host_duty_prev = host_duty; host_en_prev = host_en;
   }
}
static void set_pwm1_duty(unsigned int d) { host_duty = (int)d; host_reportar(); }
static void output_high(int p) { if (p == PIN_C0) { host_en = 1; host_reportar(); } }
static void output_low(int p)  { if (p == PIN_C0) { host_en = 0; host_reportar(); } }
static void output_toggle(int p) { (void)p; }
static void setup_timer_2(int d, int pr, int ps) { (void)pr; (void)ps; host_div = d; host_reportar(); }
static void setup_ccp1(int x) { (void)x; }
static void setup_timer_1(int x) { (void)x; }
static void set_timer1(unsigned int v) { (void)v; }
static unsigned int get_timer1(void) { return 0; }
static void setup_adc_ports(int x) { (void)x; }
static void setup_adc(int x) { (void)x; }
static void setup_comparator(int x) { (void)x; }
static void port_b_pullups(int x) { (void)x; }
static void ext_int_edge(int x) { (void)x; }
static void enable_interrupts(int x) { (void)x; }
static void disable_interrupts(int x) { (void)x; }
static void delay_ms(int x) { (void)x; }
static void delay_us(int x) { (void)x; }
static void set_adc_channel(int c) { host_canal = c; }

/* Modelo de la etapa buck con inyeccion en FB (R1=10k, R2=1.1k, Rinj=4.9k) */
static double host_vout(void) {
   double vc = 5.0 * (host_duty < 0 ? 0 : host_duty) / 1023.0;
   double v = 1.25 + 10000.0 * (1.25 / 1100.0 + (1.25 - vc) / 4900.0);
   if (v < 1.25) v = 1.25;
   if (getenv("HOST_VEXTRA")) v += atof(getenv("HOST_VEXTRA"));
   return v;
}
static unsigned int read_adc(void) {
   double v;
   if (host_canal == 0) v = host_vout() / 4.3;                   /* divisor 33k/10k */
   else { double i = host_en ? 0.11 * host_vout() : 0.0;          /* bomba ~1.6 A a 14.5 V */
          if (getenv("HOST_IEXTRA")) i += atof(getenv("HOST_IEXTRA"));
          v = 2.5 + 0.185 * i; }
   int a = (int)(v / 5.0 * 1023.0 + 0.5);
   if (a > 1023) a = 1023;
   if (a < 0) a = 0;
   return (unsigned int)a;
}

static long atoi32(const char *s) { return atol(s); }

/* UART */
static unsigned char host_rx[4096]; static int host_rx_n = 0, host_rx_i = 0;
static char fgetc_host(void) { return (char)host_rx[host_rx_i++]; }
#define fgetc(s) fgetc_host()

static void host_vfmt(char *dst, size_t n, const char *fmt, va_list ap) {
   char f2[256]; int j = 0;
   for (int i = 0; fmt[i] && j < 250; i++) { if (fmt[i] == 'L' && i > 0 && fmt[i-1] == '%') continue; f2[j++] = fmt[i]; }
   f2[j] = 0;
   vsnprintf(dst, n, f2, ap);
}
static void host_sprintf(char *buf, const char *fmt, ...) {
   va_list ap; va_start(ap, fmt); host_vfmt(buf, 96, fmt, ap); va_end(ap);
}
static void host_fprintf(int s, const char *fmt, ...) {
   char b[256]; va_list ap; (void)s; va_start(ap, fmt); host_vfmt(b, sizeof b, fmt, ap); va_end(ap);
   fputs(b, stdout); fflush(stdout);
}
#define sprintf host_sprintf
#define fprintf host_fprintf

/* Prototipos de las ISR definidas en el firmware */
void isr_rda(void);
void isr_ext(void);
extern unsigned int ms_ticks;

static void host_poll(void) {
   static int iniciado = 0;
   struct timespec t;
   if (!iniciado) {
      fcntl(0, F_SETFL, fcntl(0, F_GETFL) | O_NONBLOCK);
      clock_gettime(CLOCK_MONOTONIC, &host_t0);
      iniciado = 1;
   }
   clock_gettime(CLOCK_MONOTONIC, &t);
   ms_ticks = (unsigned int)((t.tv_sec - host_t0.tv_sec) * 1000 + (t.tv_nsec - host_t0.tv_nsec) / 1000000);
   unsigned char tmp[256];
   ssize_t r = read(0, tmp, sizeof tmp);
   if (r == 0) exit(0);                     /* stdin cerrado: terminar */
   for (ssize_t k = 0; k < r; k++) {
      if (tmp[k] == 0x01) { isr_ext(); continue; }
      host_rx_n = 1; host_rx_i = 0; host_rx[0] = tmp[k];
      isr_rda();
   }
   usleep(200);
}
#endif
