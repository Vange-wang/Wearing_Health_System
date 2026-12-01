/* Public synthetic fixture only: no real NVS, network or credentials. */

#include <stdint.h>
#include <stdbool.h>
#include <stddef.h>
typedef int esp_err_t;
typedef int nvs_handle_t;
typedef int portMUX_TYPE;
#define portMUX_INITIALIZER_UNLOCKED 0
static int lock_depth;
#define portENTER_CRITICAL(x) (lock_depth++)
#define portEXIT_CRITICAL(x) (lock_depth--)
#define ESP_OK 0
#define ESP_ERR_NVS_NOT_FOUND 4354
#define NVS_READONLY 0
#define ESP_LOGI(...)
typedef struct {uint8_t ipv4[4],instance[16];uint16_t port;uint32_t wifi_generation;uint64_t epoch;int64_t expires_us;} service_origin_snapshot_t;
void *memcpy(void *d,const void *s,size_t n){unsigned char *a=d;const unsigned char *b=s;for(size_t i=0;i<n;i++)a[i]=b[i];return d;}
void *memset(void *d,int v,size_t n){unsigned char *a=d;for(size_t i=0;i<n;i++)a[i]=(unsigned char)v;return d;}
int memcmp(const void *a,const void *b,size_t n){const unsigned char *x=a,*y=b;for(size_t i=0;i<n;i++)if(x[i]!=y[i])return x[i]-y[i];return 0;}
static uint8_t fixture[16];static bool nvs_present,ready_present;static unsigned opens,reads,closes;
static service_origin_snapshot_t current;
static int64_t esp_timer_get_time(void){return 100;}
static int nvs_open(const char*a,int m,nvs_handle_t*h){(void)a;(void)m;opens++;*h=1;return ESP_OK;}
static int nvs_get_blob(nvs_handle_t h,const char*k,void*r,size_t*s){(void)h;(void)k;reads++;if(!nvs_present)return ESP_ERR_NVS_NOT_FOUND;memcpy(r,fixture,16);*s=16;return ESP_OK;}
static void nvs_close(nvs_handle_t h){(void)h;closes++;}
static bool service_origin_acquire(service_origin_snapshot_t*out,bool required){(void)required;if(!ready_present)return false;*out=current;return true;}
