/* Offline-only boundary model, never an IDF source. Exercise production
 * response parsing, queueing, player loop, WAV handling and UI state. */
#include "fixture.c"
#include "wav_stream.c"
#define start capture_start
#include "voice_v2_capture.c"
#undef start
typedef struct {uint64_t epoch;} service_origin_snapshot_t;
typedef struct {uint32_t revision,turn;const char *session;} voice_v2_identity_t;
typedef struct {voice_v2_identity_t id;} voice_v2_transport_t;
typedef struct {int owner;uint32_t generation;bool duplex_reference,response_output;}codec_output_context_t;
typedef int QueueHandle_t,StaticQueue_t;
#include "wire_types.h"
static v2_psram_work_t work;
static v2_capture_t s_v2_capture;
static int s_v2_lock,s_v2_tail,s_v2_tail_quiet_frames,s_capture_fault,s_voice_tasks_ready;
static int64_t s_response_playback_started_us;
static uint8_t s_wav_pcm[2048];
static int16_t s_playback_stereo[2048];
#define MAX_FRAME WAV_STREAM_MAX_FRAME_BYTES
#define pdTRUE 1
#define DUPLEX_PLAYBACK_RESPONSE_INTERRUPTIBLE 1
#define AUDIO_SESSION_OWNER_TALK 1
#define xSemaphoreTake(...) ((void)0)
#define xSemaphoreGive(...) ((void)0)
#define esp_get_free_heap_size() 1000000
#define ESP_LOGE(...) ((void)0)
#define snprintf(...) 1
#define duplex_audio_begin_playback(...) true
#define duplex_audio_end_playback() ((void)0)
#define duplex_audio_capture_gap() ((void)0)
#define bsp_audio_tx_begin(...) ((void)0)
#define bsp_audio_tx_cancel(...) ((void)0)
#define v2_post_event(...) true
typedef int tx_dma_fence_t;
static int behavior,played_bytes,writes,peak,first_size,queued,head,tail,in_player,advances;
static v2_play_item_t q[160];
static int64_t clock_us;
static int64_t esp_timer_get_time(void){return clock_us;}
static int bsp_audio_tx_fence(uint32_t g,int *f){return behavior!=3;}
static bool bsp_audio_tx_receipt(int *f,uint64_t*c){*c=6;return true;}
static bool v2_cancelled(void*x){return behavior==4 && s_v2_tail;}
static void v2_player_task(void *);
static int send_pcm(v2_play_item_t *p){
    if(queued==160)return 0;
    q[tail++%160]=*p;queued++;if(queued>peak)peak=queued;
    if(behavior!=1)v2_player_task(NULL);
    return 1;
}
static int dequeue(v2_play_item_t*p){if(!queued)return 0;queued--;*p=q[head++%160];return 1;}
#define xQueueSend(q,p,t) send_pcm(p)
#define xQueueReceive(q,p,t) dequeue(p)
#define xQueueReset(q) (queued=0)
#define uxQueueMessagesWaiting(q) queued
static void delay(void){
    clock_us+=10000;
    if(queued)v2_player_task(NULL);
    if(s_v2_tail)s_v2_tail_quiet_frames++;
}
#undef vTaskDelay
#define vTaskDelay(n) delay()
static int codec_output_write(codec_output_context_t *ctx,const uint8_t *s,size_t n){
    if(!writes)first_size=n;
    writes++;if(behavior==2)return -1;
    played_bytes+=n;s_response_playback_started_us=1;return (int)n;
}
typedef struct {int valuedouble;} cJSON;
static cJSON json;
static cJSON *cJSON_ParseWithLength(const char *p,size_t n){
    int v=0;for(int i=0;i<n;i++)if(p[i]>='0' && p[i]<='9')v=v*10+p[i]-'0';
    json.valuedouble=p[2]=='s'?(p[10]=='t'):v;return &json;
}
#define cJSON_GetObjectItemCaseSensitive(j,k) (j)
#define cJSON_IsBool(x) ((x)!=NULL)
#define cJSON_IsNumber(x) ((x)!=NULL)
#define cJSON_IsTrue(x) ((x)->valuedouble!=0)
#define cJSON_Delete(x) ((void)0)
static const uint8_t *wire;
static size_t left_wire;
static bool v2_read(voice_v2_transport_t *t,void *p,size_t n){
    if(n>left_wire)return false;
    memcpy(p,wire,n);wire+=n;left_wire-=n;return true;
}
static void notify_frame(uint32_t g,uint32_t r,uint32_t f){advances++;caption_ui_played(g,r,f);}
#define caption_ui_played notify_frame
#include "wire_runtime.h"
API int feed(unsigned g,unsigned r,int mode_id,const uint8_t *data,int n){
    gen=g;wire=data;left_wire=n;behavior=mode_id;
    writes=played_bytes=first_size=peak=advances=queued=head=tail=0;
    s_v2_capture=(v2_capture_t){.generation=g,.revision=r,.waiting=true};
    s_v2_work=&work;
    voice_v2_transport_t t={.id={r,1,"test"}};
    v2_cancel_context_t c={.generation=g,.revision=r,.origin={1}};
    return v2_receive(&t,&c);
}
API int stats(int k){return k==0?first_size:k==1?played_bytes:k==2?writes:k==3?advances:peak;}


