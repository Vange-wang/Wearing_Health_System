#include "wake_engine.h"

#include <string.h>

#ifndef WAKE_ENGINE_HOST_TEST
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_memory_utils.h"
#include "esp_wn_iface.h"
#include "esp_wn_models.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "model_path.h"
#endif

#define WAKE_WORD_MODEL "wn9_miaomiaotongxue_tts"
#define SPEECH_THRESHOLD 500
#define TAIL_CONFIRM_LOW_FRAMES 8U
#define TAIL_CONFIRM_MAX_FRAMES 30U
#define TAIL_RECOVERY_FRAMES 64U
#define FIRST_SPEECH_FRAMES 10U
#define RECENT_MASK ((1U << FIRST_SPEECH_FRAMES) - 1U)
_Static_assert(FIRST_SPEECH_FRAMES == 10U && FIRST_SPEECH_FRAMES <= TAIL_CONFIRM_MAX_FRAMES,
               "Last 10 frames of the 30-frame deadline");
_Static_assert(WAKE_ENGINE_FRAME_SAMPLES == 160U, "10 ms frame required");
#define UPLOAD_PRE_ROLL_SAMPLES 3200U
#define NO_SPEECH_SAMPLES 960000U
#define END_LOW_FRAMES 8U
#define RECOVERY_HIGH_FRAMES 6U
#define END_WINDOW_SAMPLES 4800U
#define MAX_CAPTURE_SAMPLES 240000U
#define RESPONSE_NO_PROGRESS_US 30000000LL
#define PRE_ROLL_BUFFER_BYTES \
    (WAKE_ENGINE_PRE_ROLL_SAMPLES * sizeof(int16_t))
#define HOLD_BUFFER_BYTES (WAKE_ENGINE_HOLD_SAMPLES * sizeof(int16_t))
#define WAKE_AUDIO_BUFFER_BYTES (PRE_ROLL_BUFFER_BYTES + HOLD_BUFFER_BYTES)

typedef struct {
    wake_engine_state_t state;
    wake_engine_trigger_mode_t mode;
    uint32_t generation;
    uint32_t events;
    bool begin_pending;
    bool deferred_input;
    bool ack_pending;
    bool ack_speech_detected;
    bool ack_protected;
    bool ack_completion_pending;
    uint32_t tail_low_frames;
    uint32_t tail_total_frames;
    uint32_t tail_quiet_mask;
    uint64_t idle_voiced_mask, tail_room_energy;
    uint32_t idle_frames;
    unsigned room_index,room_ref,room_power,room_early;
    int32_t room_lag;
    bool after_play;
    bool after_ack;
    bool retry_wake, repeated_ack;
    uint32_t followup_left, replaced;
    uint64_t tail_peak, tail_min;
    uint32_t tail_strong;
    bool tail_extended;
    uint32_t retry_remaining, retry_quiet;
    uint32_t voice_bits, rise_bits, strong_bits;
    uint64_t previous_energy, far_previous;
    uint32_t far_activity, far_rises;
    bool far_input;
    /* Short-lived only after our own completed cue. Never enable for
     * open follow-up, interjection, retry or key capture. */
    uint32_t local_floor,local_prev,local_bits,local_rise,local_fall;
    uint32_t local_shape,local_zc,local_accent;
    bool local_input;
    uint32_t first_speech_frames;
    uint32_t wait_samples;
    bool stop_pending;
    uint32_t stop_generation;
    bool stop_cancel_round;
    uint32_t end_low_frames;
    bool end_pending;
    uint32_t end_window_samples;
    uint32_t recovery_high_frames;
    bool hold_flush_ready;
    bool cancel_round;
    uint32_t upload_samples;
    bool duration_stop_set;
    bool unbound_cancel_requested;
    uint64_t pending_ticket;
} wake_state_t;

typedef struct {
    uint32_t generation;
    size_t ring_pending;
    size_t in_flight_bytes;
    size_t framing_pending;
} wake_backlog_t;

static wake_state_t s_state;
/* Never reset on round/init/key changes: stale tickets must not acquire a new owner. */
static uint64_t s_pending_sequence;
static uint64_t next_pending_ticket_locked(void)
{
    if(s_pending_sequence==UINT64_MAX)return 0U; /* No identity reuse at exhaustion. */
    return ++s_pending_sequence;
}
#ifndef WAKE_ENGINE_UNBOUND_TEST_STEP
#define WAKE_ENGINE_UNBOUND_TEST_STEP(x) ((void)0)
#endif
#ifdef VOICE_WAKE_DIAGNOSTICS
static uint32_t s_diag_frames,s_diag_detect_calls,s_diag_model_hits;
static uint32_t s_diag_voiced_frames,s_diag_soft_starts;
#define WDIAG_INC(x) ((void)__atomic_fetch_add(&(x),1U,__ATOMIC_RELAXED))
#else
#define WDIAG_INC(x) ((void)0)
#endif
#ifdef WAKE_ENGINE_HOST_TEST
static int16_t s_pre_roll_storage[WAKE_ENGINE_PRE_ROLL_SAMPLES];
static int16_t s_hold_storage[WAKE_ENGINE_HOLD_SAMPLES];
static int16_t *s_pre_roll = s_pre_roll_storage;
static int16_t *s_hold = s_hold_storage;
#else
static int16_t *s_wake_audio_buffers;
static int16_t *s_pre_roll;
static int16_t *s_hold;
#endif
static size_t s_pre_read;
static size_t s_pre_write;
static size_t s_pre_count;
static size_t s_hold_read;
static size_t s_hold_write;
static size_t s_hold_count;
static wake_backlog_t s_backlog;
static uint64_t s_sample_index;

#ifdef WAKE_ENGINE_HOST_TEST
static wake_engine_test_detector_t s_test_detector;
static void *s_test_detector_context;
static void state_lock(void) {}
static void state_unlock(void) {}
static void pre_roll_lock(void) {}
static void pre_roll_unlock(void) {}
static void hold_lock(void) {}
static void hold_unlock(void) {}
static void backlog_lock(void) {}
static void backlog_unlock(void) {}
#else
static const char *TAG = "wake_engine";
static StaticSemaphore_t s_state_lock_storage;
static StaticSemaphore_t s_pre_roll_lock_storage;
static StaticSemaphore_t s_hold_lock_storage;
static StaticSemaphore_t s_backlog_lock_storage;
static SemaphoreHandle_t s_state_lock;
static SemaphoreHandle_t s_pre_roll_lock;
static SemaphoreHandle_t s_hold_lock;
static SemaphoreHandle_t s_backlog_lock;
static srmodel_list_t *s_models;
static const esp_wn_iface_t *s_wakenet;
static model_iface_data_t *s_wakenet_data;
static int16_t *s_wakenet_input;
static size_t s_wakenet_chunk_samples;
static size_t s_wakenet_input_count;
/* Only the PCM producer touches partial model samples during retry. */
static bool s_retry_inflight, s_retry_erase;

static void state_lock(void)
{
    if (s_state_lock != NULL) {
        xSemaphoreTake(s_state_lock, portMAX_DELAY);
    }
}

static void state_unlock(void)
{
    if (s_state_lock != NULL) {
        xSemaphoreGive(s_state_lock);
    }
}

static void pre_roll_lock(void)
{
    if (s_pre_roll_lock != NULL) {
        xSemaphoreTake(s_pre_roll_lock, portMAX_DELAY);
    }
}

static void pre_roll_unlock(void)
{
    if (s_pre_roll_lock != NULL) {
        xSemaphoreGive(s_pre_roll_lock);
    }
}

static void hold_lock(void)
{
    if (s_hold_lock != NULL) {
        xSemaphoreTake(s_hold_lock, portMAX_DELAY);
    }
}

static void hold_unlock(void)
{
    if (s_hold_lock != NULL) {
        xSemaphoreGive(s_hold_lock);
    }
}

static void backlog_lock(void)
{
    if (s_backlog_lock != NULL) {
        xSemaphoreTake(s_backlog_lock, portMAX_DELAY);
    }
}

static void backlog_unlock(void)
{
    if (s_backlog_lock != NULL) {
        xSemaphoreGive(s_backlog_lock);
    }
}
#endif

static void clear_pre_roll(void)
{
    pre_roll_lock();
    if (s_pre_roll != NULL) {
        memset(s_pre_roll, 0, PRE_ROLL_BUFFER_BYTES);
    }
    s_pre_read = 0;
    s_pre_write = 0;
    s_pre_count = 0;
    pre_roll_unlock();
}

static void append_pre_roll_locked(const int16_t *samples, size_t sample_count)
{
    for (size_t i = 0; i < sample_count; ++i) {
        if (s_pre_count == WAKE_ENGINE_PRE_ROLL_SAMPLES) {
            s_pre_read = (s_pre_read + 1U) % WAKE_ENGINE_PRE_ROLL_SAMPLES;
            s_pre_count--;
        }
        s_pre_roll[s_pre_write] = samples[i];
        s_pre_write = (s_pre_write + 1U) % WAKE_ENGINE_PRE_ROLL_SAMPLES;
        s_pre_count++;
    }
}

static void append_pre_roll(const int16_t *samples, size_t sample_count)
{
    pre_roll_lock();
    append_pre_roll_locked(samples, sample_count);
    pre_roll_unlock();
}

static void clear_hold(void)
{
    hold_lock();
    if (s_hold != NULL) {
        memset(s_hold, 0, HOLD_BUFFER_BYTES);
    }
    s_hold_read = 0;
    s_hold_write = 0;
    s_hold_count = 0;
    hold_unlock();
}

static bool append_hold(const int16_t *samples, size_t sample_count)
{
    bool accepted = true;
    hold_lock();
    for (size_t i = 0; i < sample_count; ++i) {
        if (s_hold_count == WAKE_ENGINE_HOLD_SAMPLES) {
            accepted = false;
            break;
        }
        s_hold[s_hold_write] = samples[i];
        s_hold_write = (s_hold_write + 1U) % WAKE_ENGINE_HOLD_SAMPLES;
        s_hold_count++;
    }
    hold_unlock();
    return accepted;
}

static void clear_backlog(void)
{
    backlog_lock();
    memset(&s_backlog, 0, sizeof(s_backlog));
    backlog_unlock();
}

static wake_backlog_t backlog_snapshot(void)
{
    backlog_lock();
    wake_backlog_t snapshot = s_backlog;
    backlog_unlock();
    return snapshot;
}

static void trim_pre_roll_for_upload(void)
{
    pre_roll_lock();
    if (s_pre_count > UPLOAD_PRE_ROLL_SAMPLES) {
        size_t drop = s_pre_count - UPLOAD_PRE_ROLL_SAMPLES;
        s_pre_read = (s_pre_read + drop) % WAKE_ENGINE_PRE_ROLL_SAMPLES;
        s_pre_count = UPLOAD_PRE_ROLL_SAMPLES;
    }
    pre_roll_unlock();
}

static bool s_segmented_input;
void wake_engine_enable_segmented_input(void){s_segmented_input=true;}

static void account_upload_samples(size_t sample_count)
{
    state_lock();
    if (s_state.state == WAKE_ENGINE_STATE_UPLOADING &&
        !s_state.duration_stop_set) {
        const uint32_t limit=s_segmented_input ? 1920000U : MAX_CAPTURE_SAMPLES;
        if (sample_count >= limit - s_state.upload_samples) {
            s_state.upload_samples = limit;
            s_state.duration_stop_set = true;
            s_state.stop_pending = true;
            s_state.stop_generation = s_state.generation;
            s_state.stop_cancel_round = false;
            s_state.events |= WAKE_ENGINE_EVENT_ROUND_TIMEOUT;
        } else {
            s_state.upload_samples += (uint32_t)sample_count;
        }
    }
    state_unlock();
}

static uint64_t frame_energy(const int16_t *samples, size_t sample_count)
{
    uint64_t energy = 0;
    for (size_t i = 0; i < sample_count; ++i) {
        int32_t sample = samples[i];
        energy += (uint64_t)(sample * sample);
    }
    return energy;
}

static bool speech_above_threshold(const int16_t *samples, size_t sample_count,
                                   int threshold)
{
    uint64_t energy = frame_energy(samples, sample_count);
    uint64_t threshold_energy =
        (uint64_t)threshold * threshold * sample_count;
    return energy >= threshold_energy;
}

/* Detector only. A bounded, odd transfer function boosts quiet input;
 * the voice upload, VAD, ambient baseline and ACK path retain the raw PCM.
 * Called exclusively by the single capture producer on a complete frame. */
static int16_t wake_sample(int sample)
{
    int x = sample < 0 ? -sample : sample;
    int mag = x <= 2048 ? x * 3 : 6144 + ((x - 2048) * 13 >> 4);
    return (int16_t)(sample < 0 ? -mag : mag);
}

/* One producer, fixed-size summaries. No audio retained, allocated or logged.
 * 10 ms energy and one-sample correlation. Out-of-band signals disqualify
 * this path, which is used only after a real WakeNet hit. */
typedef struct { uint16_t power; int16_t lag; uint16_t crest; } room_frame_t;
static room_frame_t recent_room[160];
static room_frame_t room_frame(const int16_t *x)
{
    uint32_t power=0,crest=0;
    int32_t lag=0,prev=0;
    for (int i=0;i<160;i++){
        int32_t v=x[i];
        if (v>2047 || v< -2047) return (room_frame_t){0};
        uint32_t square=(uint32_t)(v*v);
        power+=square;
        if(square>crest)crest=square;
        lag+=prev*v;prev=v;
    }
    if ((power>>10)>32767U) return (room_frame_t){0};
    return (room_frame_t){power>>10,lag/1024,crest>>6};
}

/* Require a stable pre-word floor and a correlated, changing foreground.
 * The reference is 400 ms long, ending 1.2 s before detection. */
static uint32_t weak_room(unsigned index)
{
    uint32_t base=0,run=0,peak_run=0,active=0,peak=0,second=0,top=0;
    int32_t prior=0;
    uint32_t onset=0,decay=0;
    bool gap=false,renewed=false;
    for (int i=0;i<40;i++){
        uint32_t e=0,mx=0;int32_t a=0;
        for (int n=0;n<4;n++){
            room_frame_t m=recent_room[index];
            if(++index==160U)index=0;
            if(!m.power)return 0;
            if(m.crest>mx)mx=m.crest;
            e+=m.power;a+=m.lag;
        }
        if(i<10){
            if(e<11000U || e>43000U || a*5>(int)e || a*5<-(int)e)return 0;
            base+=e;prior+=a;
            if(i==9){
                if(prior*12>(int)base || prior*12<-(int)base)return 0;
                base/=10;
            }
            continue;
        }
        if(e>base*4U)return 0;
        /* A foreground syllable attacks, then decays. Require at least
         * three still-audible, quieter 40 ms blocks after its peak,
         * before the first pause. A flat tone followed by a gap fails. */
        if(!gap && e>peak){peak=e;decay=0;onset=i;}
        if(!gap && i>onset && i<=onset+4 && peak>base && e*100>=base*110 && a*10>=(int)e &&
           e*20U<=7U*base+13U*peak)decay++;
        if(!gap && mx>top)top=mx;
        if(gap && e>second)second=e;
        if(e*100U>=base*112U && a*100>=(int)e*13){
            if(++run>peak_run)peak_run=run;
            active++;
        }else run=0;
        if(peak_run>=3 && e*100<base*109 && a*100<(int)e*8)gap=true;
        if(gap && e*100>=base*108 && a*100>=(int)e*10)renewed=true;
    }
    if(decay<3 || peak_run<3 || active<4 || peak*10<base*13 || peak*100<second*116 || !renewed)return 0;
    /* Reject repeated narrow-band beeps and isolated clicks. Compare
     * peak sample power to the loudest 40 ms RMS squared. */
    if(top*64U<peak*9U || top*64U>peak*40U)return 0;
    return base/4;
}

static bool detector_hit(const int16_t *raw, size_t sample_count)
{
    static int16_t samples[WAKE_ENGINE_FRAME_SAMPLES];
    if (sample_count != WAKE_ENGINE_FRAME_SAMPLES) return false;
    for (size_t i=0;i<sample_count;i++) samples[i]=wake_sample(raw[i]);
#ifdef WAKE_ENGINE_HOST_TEST
    WDIAG_INC(s_diag_detect_calls);
    return s_test_detector != NULL &&
           s_test_detector(samples, sample_count, s_test_detector_context);
#else
    bool hit = false;
    size_t offset = 0;
    while (offset < sample_count) {
        size_t available = s_wakenet_chunk_samples - s_wakenet_input_count;
        size_t copy_count = sample_count - offset;
        if (copy_count > available) {
            copy_count = available;
        }
        memcpy(s_wakenet_input + s_wakenet_input_count, samples + offset,
               copy_count * sizeof(int16_t));
        s_wakenet_input_count += copy_count;
        offset += copy_count;
        if (s_wakenet_input_count == s_wakenet_chunk_samples) {
            WDIAG_INC(s_diag_detect_calls);
            int result = s_wakenet->detect(s_wakenet_data, s_wakenet_input);
            s_wakenet_input_count = 0;
            if (result == WAKENET_DETECTED) {
                hit = true;
                break;
            }
        }
    }
    return hit;
#endif
}

#ifndef WAKE_ENGINE_HOST_TEST
bool wake_engine_init(void)
{
    if (s_state_lock == NULL) {
        s_state_lock = xSemaphoreCreateMutexStatic(&s_state_lock_storage);
    }
    if (s_pre_roll_lock == NULL) {
        s_pre_roll_lock = xSemaphoreCreateMutexStatic(&s_pre_roll_lock_storage);
    }
    if (s_hold_lock == NULL) {
        s_hold_lock = xSemaphoreCreateMutexStatic(&s_hold_lock_storage);
    }
    if (s_backlog_lock == NULL) {
        s_backlog_lock = xSemaphoreCreateMutexStatic(&s_backlog_lock_storage);
    }
    if (s_state_lock == NULL || s_pre_roll_lock == NULL || s_hold_lock == NULL ||
        s_backlog_lock == NULL) {
        ESP_LOGE(TAG, "wake:model_load_failed:lock");
        return false;
    }

    if (s_wake_audio_buffers == NULL) {
        s_wake_audio_buffers = heap_caps_calloc(
            1, WAKE_AUDIO_BUFFER_BYTES, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    }
    if (s_wake_audio_buffers == NULL ||
        !esp_ptr_external_ram(s_wake_audio_buffers)) {
        if (s_wake_audio_buffers != NULL) {
            heap_caps_free(s_wake_audio_buffers);
        }
        s_wake_audio_buffers = NULL;
        s_pre_roll = NULL;
        s_hold = NULL;
        ESP_LOGE(TAG, "wake:model_load_failed:psram_buffers");
        return false;
    }
    s_pre_roll = s_wake_audio_buffers;
    s_hold = s_wake_audio_buffers + WAKE_ENGINE_PRE_ROLL_SAMPLES;
    ESP_LOGI(TAG,
             "wake_buffers_ready caps=psram total_bytes=%u "
             "pre_roll_bytes=%u hold_bytes=%u",
             (unsigned)WAKE_AUDIO_BUFFER_BYTES,
             (unsigned)PRE_ROLL_BUFFER_BYTES,
             (unsigned)HOLD_BUFFER_BYTES);

    memset(&s_state, 0, sizeof(s_state));
    s_sample_index = 0;
    clear_pre_roll();
    clear_hold();
    clear_backlog();
    s_models = esp_srmodel_init("model");
    if (s_models == NULL) {
        ESP_LOGE(TAG, "wake:model_load_failed:model_partition");
        wake_engine_deinit();
        return false;
    }
    char *model_name = esp_srmodel_filter(s_models, ESP_WN_PREFIX,
                                          WAKE_WORD_MODEL);
    if (model_name == NULL) {
        ESP_LOGE(TAG, "wake:model_load_failed:model_filter");
        wake_engine_deinit();
        return false;
    }
    s_wakenet = esp_wn_handle_from_name(model_name);
    if (s_wakenet == NULL) {
        ESP_LOGE(TAG, "wake:model_load_failed:handle");
        wake_engine_deinit();
        return false;
    }
    s_wakenet_data = s_wakenet->create(model_name, DET_MODE_90);
    if (s_wakenet_data == NULL) {
        ESP_LOGE(TAG, "wake:model_load_failed:create");
        wake_engine_deinit();
        return false;
    }
    int threshold_before_milli = -1, threshold_after_milli = -1;
    int threshold_set = -1, fallback = 0;
    /* One-time configuration only. Keep the original inference cadence.
     * ESP-SR word indices start at 1. Verify the live value; a failed setter
     * can still have modified the model. Retry with the prior setting. */
    if (s_wakenet->get_det_threshold && s_wakenet->set_det_threshold) {
        float before = s_wakenet->get_det_threshold(s_wakenet_data, 1);
        if (before >= 0.0f && before <= 1.0f)
            threshold_before_milli = (int)(before * 1000.0f + 0.5f);
        threshold_set = s_wakenet->set_det_threshold(s_wakenet_data, 0.550f, 1);
        float actual = s_wakenet->get_det_threshold(s_wakenet_data, 1);
        if (threshold_set != 1 || !(actual >= 0.549f && actual <= 0.551f)) {
            fallback = 1;
            threshold_set = s_wakenet->set_det_threshold(s_wakenet_data, 0.620f, 1);
            actual = s_wakenet->get_det_threshold(s_wakenet_data, 1);
        }
        if (actual >= 0.0f && actual <= 1.0f)
            threshold_after_milli = (int)(actual * 1000.0f + 0.5f);
    }
    ESP_LOGI(TAG, "wake:threshold word=1 before_milli=%d requested_milli=550 set=%d after_milli=%d fallback=%d",
             threshold_before_milli, threshold_set, threshold_after_milli, fallback);
    if (s_wakenet->get_samp_rate(s_wakenet_data) != 16000 ||
        s_wakenet->get_channel_num(s_wakenet_data) != 1) {
        ESP_LOGE(TAG, "wake:model_load_failed:format");
        wake_engine_deinit();
        return false;
    }
    int chunk_samples = s_wakenet->get_samp_chunksize(s_wakenet_data);
    if (chunk_samples <= 0 || chunk_samples > 16000) {
        ESP_LOGE(TAG, "wake:model_load_failed:chunksize");
        wake_engine_deinit();
        return false;
    }
    s_wakenet_chunk_samples = (size_t)chunk_samples;
    s_wakenet_input = heap_caps_calloc(s_wakenet_chunk_samples,
                                       sizeof(int16_t),
                                       MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
    if (s_wakenet_input == NULL) {
        ESP_LOGE(TAG, "wake:model_load_failed:buffer");
        wake_engine_deinit();
        return false;
    }
    ESP_LOGI(TAG, "wake model=%s partition=model chunksize=%u", model_name,
             (unsigned)s_wakenet_chunk_samples);
    return true;
}
#else
bool wake_engine_init(void)
{
    return false;
}

bool wake_engine_init_for_test(wake_engine_test_detector_t detector,
                               void *context)
{
    memset(&s_state, 0, sizeof(s_state));
    s_sample_index = 0;
    s_test_detector = detector;
    s_test_detector_context = context;
    clear_pre_roll();
    clear_hold();
    clear_backlog();
    return detector != NULL;
}
#endif

void wake_engine_deinit(void)
{
#ifndef WAKE_ENGINE_HOST_TEST
    if (s_wakenet != NULL && s_wakenet_data != NULL) {
        s_wakenet->destroy(s_wakenet_data);
    }
    s_wakenet_data = NULL;
    s_wakenet = NULL;
    if (s_models != NULL) {
        esp_srmodel_deinit(s_models);
    }
    s_models = NULL;
    if (s_wakenet_input != NULL) {
        heap_caps_free(s_wakenet_input);
    }
    s_wakenet_input = NULL;
    s_wakenet_chunk_samples = 0;
    s_wakenet_input_count = 0;
#else
    s_test_detector = NULL;
    s_test_detector_context = NULL;
#endif
    memset(&s_state, 0, sizeof(s_state));
    s_sample_index = 0;
    clear_pre_roll();
    clear_hold();
    clear_backlog();
#ifndef WAKE_ENGINE_HOST_TEST
    if (s_wake_audio_buffers != NULL) {
        heap_caps_free(s_wake_audio_buffers);
    }
    s_wake_audio_buffers = NULL;
    s_pre_roll = NULL;
    s_hold = NULL;
#endif
}

bool wake_engine_available(void)
{
#ifdef WAKE_ENGINE_HOST_TEST
    return s_test_detector != NULL;
#else
    return s_wakenet != NULL && s_wakenet_data != NULL &&
           s_wakenet_input != NULL && s_pre_roll != NULL && s_hold != NULL;
#endif
}

/* Only at the original rejection boundary. Early detections can land
 * mid-keyword. A sustained level or one impulse is not a syllable. */
static void tail_level_locked(uint64_t energy)
{
    if (energy>s_state.tail_peak) s_state.tail_peak=energy;
    if (energy<s_state.tail_min) s_state.tail_min=energy;
    if (energy>=260U*260U*WAKE_ENGINE_FRAME_SAMPLES) s_state.tail_strong++;
}
static void tail_reset_locked(void)
{
    s_state.tail_peak=0;s_state.tail_min=UINT64_MAX;s_state.tail_strong=0;s_state.tail_extended=false;
}
static bool tail_varied_locked(void)
{
    return s_state.tail_strong>=4U && s_state.tail_peak>=s_state.tail_min*4U;
}

static void finish_detection_locked(bool retry)
{
#ifndef WAKE_ENGINE_HOST_TEST
    if (retry) {
        s_retry_inflight = false;
        if (s_retry_erase) {
            s_wakenet_input_count = 0;
            memset(s_wakenet_input, 0, s_wakenet_chunk_samples * sizeof(int16_t));
            s_retry_erase = false;
        }
    }
#endif
    (void)retry;
}

/* A loud follow-up crosses the 100 ms speech gate before a complete word
 * reaches WakeNet. Continue the existing retry window on the same producer,
 * while PCM keeps flowing to V2. Never wait for a classification to upload.
 * On a confirmed *standalone* call retire the unsealed stream like barge-in.
 * The old owner cannot bind or retire the replacement generation. */
static bool followup_call(const int16_t *samples, size_t count, uint32_t owner, bool listen)
{
    const bool hit=listen && detector_hit(samples,count);
    const unsigned low=SPEECH_THRESHOLD/3;
    const uint64_t energy=listen?0:frame_energy(samples,count);
    const bool quiet=!listen && energy<low*low*count;
    bool replace=false;
    state_lock();
    finish_detection_locked(listen);
    if (s_state.state==WAKE_ENGINE_STATE_UPLOADING && owner==s_state.generation &&
        s_state.mode==WAKE_ENGINE_MODE_WAKE && !s_state.cancel_round &&
        !s_state.stop_pending && !s_state.deferred_input && s_state.followup_left) {
        if (hit) {
            WDIAG_INC(s_diag_model_hits);
            s_state.events |= WAKE_ENGINE_EVENT_MODEL_HIT;
            s_state.retry_remaining=TAIL_CONFIRM_MAX_FRAMES;
            s_state.retry_quiet=0;
            tail_reset_locked();
        } else if (s_state.retry_remaining) {
            s_state.retry_remaining--;
            tail_level_locked(energy);
            s_state.retry_quiet=quiet?s_state.retry_quiet+1U:0;
            if (s_state.retry_quiet>=TAIL_CONFIRM_LOW_FRAMES) {
                memset(&s_state,0,sizeof(s_state));
                s_state.replaced=owner;
                s_state.mode=WAKE_ENGINE_MODE_WAKE;
                s_state.state=WAKE_ENGINE_STATE_ACK_PLAYING;
                s_state.begin_pending=true;
                s_state.pending_ticket=next_pending_ticket_locked();
                s_state.ack_protected=s_state.ack_pending=true;
                s_state.repeated_ack=true;
                s_state.events=WAKE_ENGINE_EVENT_TRIGGERED;
                replace=true;
            } else if (!s_state.retry_remaining) {
                if (!s_state.tail_extended && tail_varied_locked()) {
                    s_state.retry_remaining=TAIL_RECOVERY_FRAMES-TAIL_CONFIRM_MAX_FRAMES;
                    s_state.tail_extended=true; /* tail only, no new inference */
                } else s_state.followup_left=0;
            }
        } else s_state.followup_left--;
    }
    state_unlock();
    if (replace) {clear_pre_roll();clear_hold();clear_backlog();}
    return replace;
}

bool wake_engine_replaced_upload(uint32_t generation)
{
    state_lock();
    bool replaced=generation && s_state.replaced==generation;
    state_unlock();
    return replaced;
}

wake_engine_frame_route_t wake_engine_process_frame(const int16_t *samples,
                                                     size_t sample_count)
{
    return wake_engine_process_frame_hint(samples, sample_count, false, 0);
}

/* A candidate must have positive adjacent-sample correlation and
 * alternating polarity. Returns zero for DC, clicks and broad noise.
 * All scans run outside the mutex and only on energy-qualified frames. */
static unsigned question_shape(const int16_t *x,uint64_t energy)
{
    uint64_t diff=0;
    unsigned crossings=0;
    for(unsigned i=1;i<WAKE_ENGINE_FRAME_SAMPLES;i++){
        int32_t delta=(int32_t)x[i]-x[i-1];
        diff+=(uint64_t)((int64_t)delta*delta);
        crossings+=((x[i]<0)!=(x[i-1]<0));
    }
    return crossings>=2 && crossings<=48 && diff<energy && diff>energy/256U ? crossings:0;
}

/* A voiced accent needs both a non-sinusoidal crest and a recent
 * periodic component. Only examined during the short first-question
 * window on frames with positive correlation. */
static bool question_accent(const int16_t *x,uint32_t power)
{
    int32_t peak=0;
    for(unsigned i=0;i<160;i++){
        int32_t v=x[i];if(v<0)v=-v;
        if(v>peak)peak=v;
    }
    if((uint32_t)(peak*peak)<power*6U)return false;
    for(unsigned lag=32;lag<=100;lag+=4){
        int32_t sum=0,err=0;
        for(unsigned j=lag;j<160;j+=2){
            int32_t a=x[j]>>2,b=x[j-lag]>>2;
            sum+=a*a+b*b;
            err+=(a-b)*(a-b);
        }
        if(err*4<sum)return true;
    }
    return false;
}

/* Local room power uses 20 frames after the prompt tail. It does not
 * depend on a VAD that may never fire for the quiet question. */
static bool question_onset_locked(uint32_t power,unsigned zc,bool accent)
{
    unsigned n=s_state.wait_samples/WAKE_ENGINE_FRAME_SAMPLES;
    if(n<=15)return false;
    if(n<=35){
        s_state.local_floor+=(power>100000U?100000U:power);
        if(n==35)s_state.local_floor=(s_state.local_floor+19U)/20U;
        return false;
    }
    uint32_t floor=s_state.local_floor;
    if(floor==0 || floor>120U*120U)return false;
    bool voice=zc && power>=floor*5U && power>=36U*36U && power<780U*780U;
    unsigned prev=s_state.local_prev;
    bool rise=voice && prev && power*2U>=prev*3U;
    bool fall=voice && prev && prev*2U>=power*3U;
    s_state.local_accent=((s_state.local_accent<<1)|(voice && accent))&0x3fffU;
    bool shape=voice && prev && (zc+4U<=s_state.local_zc || s_state.local_zc+4U<=zc);
    s_state.local_zc=zc;
    s_state.local_prev=voice?power:0;
    s_state.local_bits=((s_state.local_bits<<1)|voice)&0x3fffU;
    s_state.local_rise=((s_state.local_rise<<1)|rise)&0x1fffU;
    s_state.local_fall=((s_state.local_fall<<1)|fall)&0x1fffU;
    s_state.local_shape=((s_state.local_shape<<1)|shape)&0x1fffU;
    return voice && __builtin_popcount(s_state.local_accent)>=3 && __builtin_popcount(s_state.local_bits)>=6 &&
           __builtin_popcount(s_state.local_rise)>=1 && s_state.local_fall &&
           __builtin_popcount(s_state.local_shape)>=1;
}

wake_engine_frame_route_t wake_engine_process_frame_hint(
    const int16_t *samples, size_t sample_count, bool voiced, uint64_t noise_sum)
{
    if (samples == NULL || sample_count != WAKE_ENGINE_FRAME_SAMPLES ||
        !wake_engine_available()) {
        return WAKE_ENGINE_ROUTE_DROP;
    }

    state_lock();
    s_sample_index += sample_count;
    if(s_state.unbound_cancel_requested && s_state.generation==0 &&
       s_state.mode==WAKE_ENGINE_MODE_WAKE) {
        const uint64_t ticket=s_state.pending_ticket;
        state_unlock();
        WDIAG_INC(s_diag_frames); /* Preserve R13 valid-frame accounting on this cold exit. */
        /* Only the original frame producer clears its unbound wake buffers.
         * A concurrent key owns audio_session's separate ring, never these. */
        WAKE_ENGINE_UNBOUND_TEST_STEP(1);
        clear_pre_roll();clear_hold();clear_backlog();
        WAKE_ENGINE_UNBOUND_TEST_STEP(2);
        state_lock();
        if(s_state.unbound_cancel_requested && s_state.pending_ticket==ticket &&
           s_state.generation==0 && s_state.mode==WAKE_ENGINE_MODE_WAKE) {
            memset(&s_state,0,sizeof(s_state));
            s_state.events=WAKE_ENGINE_EVENT_UNBOUND_CANCELLED;
        }
        const bool key_handover=s_state.mode==WAKE_ENGINE_MODE_KEY && s_state.generation!=0;
        state_unlock();
        return key_handover?WAKE_ENGINE_ROUTE_MAIN:WAKE_ENGINE_ROUTE_DROP;
    }
    wake_engine_state_t state = s_state.state;
    const uint32_t owner = s_state.generation;
    bool retry = state == WAKE_ENGINE_STATE_WAIT_SPEECH && !s_state.begin_pending &&
                 !s_state.cancel_round && !s_state.ack_protected && !s_state.ack_completion_pending &&
                 ((!owner && s_state.retry_wake && s_state.wait_samples >= (s_state.after_play ? 48000U : 32000U)) ||
                  (owner && s_state.after_ack && !s_state.repeated_ack && s_state.wait_samples >= 96000U));
    bool follow=state==WAKE_ENGINE_STATE_UPLOADING && s_state.followup_left &&
        s_state.mode==WAKE_ENGINE_MODE_WAKE && !s_state.cancel_round && !s_state.stop_pending;
    /* Never run inference during the endpoint hold/commit window. */
    follow=follow && (!s_state.end_pending || s_state.retry_remaining);
    bool scan=follow && !s_state.retry_remaining;
#ifndef WAKE_ENGINE_HOST_TEST
    if (retry || scan) s_retry_inflight = true;
#endif
    bool listen = retry && !s_state.retry_remaining && s_state.wait_samples < NO_SPEECH_SAMPLES;
    bool far_input = s_state.far_input && s_state.mode == WAKE_ENGINE_MODE_WAKE;
    bool question = state==WAKE_ENGINE_STATE_WAIT_SPEECH && owner && s_state.after_ack && s_state.wait_samples<96000U &&
                    !s_state.cancel_round && !s_state.stop_pending;
    uint32_t onset_floor=question && s_state.wait_samples>=35U*WAKE_ENGINE_FRAME_SAMPLES?
                         s_state.local_floor:0;
    uint32_t room_floor=s_state.local_input && s_state.mode==WAKE_ENGINE_MODE_WAKE?
                        s_state.local_floor:0;
    /* Reserve the old playback append before publishing WAIT. Copy after
     * dropping state. Never acquire state while holding the pre-roll lock. */
    if (state == WAKE_ENGINE_STATE_PLAYING) pre_roll_lock();
    state_unlock();

    WDIAG_INC(s_diag_frames);
    if (state == WAKE_ENGINE_STATE_IDLE) {
        const bool hit = detector_hit(samples, sample_count);
        const room_frame_t room=room_frame(samples);
        /* Use the existing VAD's pre-speech room estimate only after idle.
         * Strong foreground votes must precede a genuine detector hit. */
        bool foreground = voiced && noise_sum &&
            noise_sum <= 260U * 260U * sample_count &&
            frame_energy(samples, sample_count) >= noise_sum * 9U;
        state_lock();
        if (s_state.state == WAKE_ENGINE_STATE_IDLE) {
            s_state.idle_voiced_mask = (s_state.idle_voiced_mask << 1) | foreground;
            recent_room[s_state.room_index]=room;
            if (++s_state.room_index==160U)s_state.room_index=0;
            if (s_state.idle_frames < 160U) s_state.idle_frames++;
            if (foreground) s_state.tail_room_energy = noise_sum;
            if (!hit) {
                state_unlock();
                return WAKE_ENGINE_ROUTE_DROP;
            }
            if (s_state.idle_frames < 100U ||
                __builtin_popcountll(s_state.idle_voiced_mask) < 4) {
                s_state.tail_room_energy = 0;
            }
            s_state.room_ref=(!s_state.tail_room_energy && s_state.idle_frames==160U)?
                weak_room(s_state.room_index):0;
            s_state.room_early=s_state.room_power=0;
            s_state.room_lag=0;
            s_state.idle_frames = 0;
            s_state.idle_voiced_mask = 0;
            WDIAG_INC(s_diag_model_hits);
            s_state.state = WAKE_ENGINE_STATE_WAKE_TAIL_CONFIRM;
            s_state.mode = WAKE_ENGINE_MODE_WAKE;
            s_state.generation = 0;
            s_state.begin_pending = true;
            s_state.pending_ticket=next_pending_ticket_locked();s_state.unbound_cancel_requested=false;
            s_state.ack_pending = false;
            s_state.tail_low_frames = 0;
            s_state.tail_total_frames = 0;
            tail_reset_locked();
            s_state.tail_quiet_mask = 0;
            s_state.first_speech_frames = 0;
            s_state.wait_samples = 0;
            s_state.repeated_ack = false;
            s_state.retry_remaining = 0;
            s_state.events |= WAKE_ENGINE_EVENT_MODEL_HIT;
            state_unlock();
            clear_pre_roll();
            clear_hold();
            clear_backlog();
            return WAKE_ENGINE_ROUTE_DROP;
        }
        state_unlock();
        return WAKE_ENGINE_ROUTE_DROP;
    }

    if (state == WAKE_ENGINE_STATE_WAKE_TAIL_CONFIRM) {
        uint64_t tail_energy = frame_energy(samples, sample_count);
        const room_frame_t room=room_frame(samples);
        const uint64_t low = SPEECH_THRESHOLD / 3;
        bool below_tail_threshold = tail_energy < low * low * sample_count;
        bool rejected = false;
        state_lock();
        if (s_state.state == WAKE_ENGINE_STATE_WAKE_TAIL_CONFIRM &&
            s_state.mode == WAKE_ENGINE_MODE_WAKE) {
            /* Bound the extra allowance to a return within 25% RMS of
             * the measured room. Never admit ongoing VAD speech this way. */
            if (!voiced && s_state.tail_room_energy &&
                tail_energy <= 300U * 300U * sample_count &&
                tail_energy * 16U <= s_state.tail_room_energy * 25U) {
                below_tail_threshold = true;
            }
            s_state.tail_total_frames++;
            tail_level_locked(tail_energy);
            s_state.tail_quiet_mask = ((s_state.tail_quiet_mask << 1) |
                                       (uint32_t)below_tail_threshold) & RECENT_MASK;
            if (below_tail_threshold) {
                s_state.tail_low_frames++;
            } else {
                s_state.tail_low_frames = 0;
            }
            /* Only at the old reject boundary: allow a single interrupted
             * silence (9/10 low, final 4 quiet). No extended ACK wait. */
            uint32_t gaps = RECENT_MASK ^ s_state.tail_quiet_mask;
            bool settling = s_state.tail_total_frames == TAIL_CONFIRM_MAX_FRAMES &&
                            s_state.tail_low_frames >= 4U && (gaps & (gaps - 1U)) == 0;
            /* An additional decision only at the old rejection point. No
             * earlier release, relaxed model threshold, or extra wait. */
            bool returned=false;
            if(s_state.room_ref && s_state.tail_total_frames>18U && s_state.tail_total_frames<=30U){
                unsigned ref=s_state.room_ref;
                if(voiced || room.power*10U<ref*6U || room.power*10U>ref*19U)
                    s_state.room_ref=0;
                else if(s_state.tail_total_frames<=26U)
                    s_state.room_early+=room.power;
                else {
                    s_state.room_power+=room.power;
                    s_state.room_lag+=room.lag;
                    if(s_state.tail_total_frames==TAIL_CONFIRM_MAX_FRAMES && !tail_varied_locked()) {
                        /* Last 40 ms must resemble the reference. A raised
                         * preceding 80 ms must be decaying, never rising. */
                        int32_t sum=(int32_t)s_state.room_power;
                        bool settled=s_state.room_early<=ref*8U*117U/100U &&
                            s_state.room_lag*10<sum && s_state.room_lag*10> -sum;
                        bool fading=s_state.room_early>=(uint32_t)sum*22U/10U &&
                                    s_state.room_early<=ref*8U*14U/10U &&
                            s_state.room_lag*8<sum && s_state.room_lag*8> -sum &&
                            room.lag*10<(int)room.power && room.lag*10>-(int)room.power;
                        returned=(settled || fading) && sum*100>=(int32_t)ref*4*85 &&
                            sum*100<=(int32_t)ref*4*117 && room.power*100U<=ref*115U;
                    }
                }
            }
            if (s_state.tail_low_frames >= TAIL_CONFIRM_LOW_FRAMES || settling || returned) {
                s_state.state = WAKE_ENGINE_STATE_ACK_PLAYING;
                s_state.ack_protected = true;
                s_state.ack_completion_pending = false;
                s_state.ack_speech_detected = false;
                s_state.ack_pending = true;
                s_state.events |= WAKE_ENGINE_EVENT_TRIGGERED;
            } else if (s_state.tail_total_frames >= TAIL_RECOVERY_FRAMES ||
                       (s_state.tail_total_frames == TAIL_CONFIRM_MAX_FRAMES &&
                        !tail_varied_locked())) {
                s_state.state = WAKE_ENGINE_STATE_IDLE;
                s_state.begin_pending = false;
                s_state.ack_pending = false;
                s_state.events |= WAKE_ENGINE_EVENT_CANDIDATE_REJECTED;
                if (s_state.generation != 0) {
                    s_state.stop_pending = true;
                    s_state.stop_generation = s_state.generation;
                    s_state.stop_cancel_round = true;
                    s_state.cancel_round = true;
                } else {
                    s_state.mode = WAKE_ENGINE_MODE_NONE;
                }
                rejected = true;
            }
        }
        state_unlock();
        if (rejected) {
            clear_pre_roll();
            clear_hold();
            clear_backlog();
        }
        return WAKE_ENGINE_ROUTE_DROP;
    }

    if (state == WAKE_ENGINE_STATE_ACK_PLAYING) {
        append_pre_roll(samples, sample_count);
        return WAKE_ENGINE_ROUTE_DROP;
    }

    if (state == WAKE_ENGINE_STATE_PLAYING) {
        append_pre_roll_locked(samples, sample_count);
        pre_roll_unlock();
        return WAKE_ENGINE_ROUTE_DROP;
    }

    if (state == WAKE_ENGINE_STATE_UPLOADING) {
        if (follow && followup_call(samples,sample_count,owner,scan)) return WAKE_ENGINE_ROUTE_DROP;
        state_lock();
        bool staging=s_state.begin_pending || s_state.deferred_input;
        uint32_t staging_generation=s_state.generation;
        state_unlock();
        if(staging) {
            /* Once speech is confirmed, never roll away its first samples
             * while the old response unwinds. Capacity failure is explicit. */
            pre_roll_lock();
            bool fits=sample_count<=WAKE_ENGINE_PRE_ROLL_SAMPLES-s_pre_count;
            if(fits)for(size_t i=0;i<sample_count;i++) {
                s_pre_roll[s_pre_write]=samples[i];
                s_pre_write=(s_pre_write+1U)%WAKE_ENGINE_PRE_ROLL_SAMPLES;
                s_pre_count++;
            }
            pre_roll_unlock();
            if(!fits) {
                if(staging_generation)wake_engine_report_capture_overflow(staging_generation);
                else {
                    state_lock();
                    s_state.begin_pending=false;s_state.deferred_input=false;
                    s_state.state=WAKE_ENGINE_STATE_WAIT_SPEECH;
                    s_state.first_speech_frames=0;s_state.wait_samples=0;
                    s_state.events|=WAKE_ENGINE_EVENT_BUFFER_OVERFLOW;
                    state_unlock();clear_pre_roll();
                }
            }
            return WAKE_ENGINE_ROUTE_DROP;
        }
        account_upload_samples(sample_count);
        state_lock();
        wake_engine_trigger_mode_t mode = s_state.mode;
        bool end_pending = s_state.end_pending;
        state_unlock();
        if (mode == WAKE_ENGINE_MODE_KEY) {
            return WAKE_ENGINE_ROUTE_MAIN;
        }
        if (mode != WAKE_ENGINE_MODE_WAKE) {
            return WAKE_ENGINE_ROUTE_DROP;
        }

        if (end_pending) {
            if (!append_hold(samples, sample_count)) {
                wake_engine_report_capture_overflow(wake_engine_generation());
                clear_hold();
                return WAKE_ENGINE_ROUTE_DROP;
            }
            bool recovered = false;
            bool window_full = false;
            uint32_t generation = 0;
            state_lock();
            if (s_state.state == WAKE_ENGINE_STATE_UPLOADING &&
                s_state.mode == WAKE_ENGINE_MODE_WAKE && s_state.end_pending) {
                s_state.end_window_samples += (uint32_t)sample_count;
                generation = s_state.generation;
                if (room_floor ? frame_energy(samples,sample_count)>=
                       (room_floor*2U+28U*28U)*sample_count :
                       speech_above_threshold(samples, sample_count,far_input && voiced ? 86 : SPEECH_THRESHOLD)) {
                    s_state.recovery_high_frames++;
                } else {
                    s_state.recovery_high_frames = 0;
                }
                /* Count the 80 ms plus the leading speech boundary in the weak path
                 * toward its 300 ms silence budget. Original strong path unchanged. */
                window_full = s_state.end_window_samples >=
                    (room_floor?END_WINDOW_SAMPLES-(END_LOW_FRAMES+1U)*WAKE_ENGINE_FRAME_SAMPLES:END_WINDOW_SAMPLES);
                if (!window_full &&
                    s_state.recovery_high_frames >= RECOVERY_HIGH_FRAMES) {
                    s_state.end_pending = false;
                    s_state.end_low_frames = 0;
                    s_state.hold_flush_ready = true;
                    s_state.events |= WAKE_ENGINE_EVENT_SPEECH_CONTINUE;
                    recovered = true;
                }
            }
            state_unlock();
            if (window_full) {
#ifndef WAKE_ENGINE_HOST_TEST
                wake_backlog_t snapshot = backlog_snapshot();
                ESP_LOGI(TAG,
                         "wake:backlog(ring=%u,in_flight=%u,framing=%u) generation=%u",
                         (unsigned)snapshot.ring_pending,
                         (unsigned)snapshot.in_flight_bytes,
                         (unsigned)snapshot.framing_pending,
                         (unsigned)generation);
#endif
                state_lock();
                if (s_state.state == WAKE_ENGINE_STATE_UPLOADING &&
                    s_state.mode == WAKE_ENGINE_MODE_WAKE &&
                    s_state.generation == generation && s_state.end_pending) {
                    s_state.end_pending = false;
                    s_state.stop_pending = true;
                    s_state.stop_generation = generation;
                    /* Stop the producer, but keep the HTTP round alive so the
                     * consumer can drain transient ring/in-flight/framing
                     * backlog and send the terminating zero chunk. A genuine
                     * transport stall is still bounded by the HTTP timeout. */
                    s_state.stop_cancel_round = false;
                    s_state.cancel_round = false;
                    s_state.events |= WAKE_ENGINE_EVENT_SPEECH_END;
                }
                state_unlock();
                clear_hold();
            }
            (void)recovered;
            return WAKE_ENGINE_ROUTE_HOLD;
        }

        bool below_end_threshold = room_floor ?
            frame_energy(samples,sample_count)<(room_floor+room_floor/2U+18U*18U)*sample_count :
            !speech_above_threshold(samples, sample_count, far_input && voiced ? 65 : SPEECH_THRESHOLD / 3);
        state_lock();
        if (s_state.state == WAKE_ENGINE_STATE_UPLOADING &&
            s_state.mode == WAKE_ENGINE_MODE_WAKE && !s_state.end_pending) {
            if (below_end_threshold) {
                s_state.end_low_frames++;
            } else {
                s_state.end_low_frames = 0;
            }
            if (s_state.end_low_frames >= END_LOW_FRAMES) {
                s_state.end_pending = true;
                s_state.end_window_samples = 0;
                s_state.recovery_high_frames = 0;
                s_state.events |= WAKE_ENGINE_EVENT_SPEECH_END_PENDING;
            }
        }
        state_unlock();
        return WAKE_ENGINE_ROUTE_MAIN;
    }

    if (state != WAKE_ENGINE_STATE_WAIT_SPEECH) {
        return WAKE_ENGINE_ROUTE_DROP;
    }

    append_pre_roll(samples, sample_count);
    const uint64_t energy = frame_energy(samples, sample_count);
    bool above = energy >= SPEECH_THRESHOLD * SPEECH_THRESHOLD * sample_count;
    /* Keep complete utterances contiguous during a retry. The original
     * strong start still wins on the same frame, even with a model hit. */
    bool retry_hit = listen && detector_hit(samples, sample_count);
    /* A separate weak-speech vote requires an independent VAD decision,
     * measured low ambient power, and a voiced, correlated waveform. */
    bool far = !retry && voiced && noise_sum && noise_sum <= 70U * 70U * sample_count &&
               energy < 780U * 780U * sample_count && energy >= 65U * 65U * sample_count && energy >= noise_sum * 16U;
    if (far) {
        uint64_t variation = 0;
        for (size_t i=1;i<sample_count;i++) {
            int64_t delta = (int32_t)samples[i] - samples[i-1];
            variation += (uint64_t)(delta*delta);
        }
        far = variation < energy * 3U / 2U && variation > (energy >> 11);
    }
    uint32_t power=question?(uint32_t)(energy/WAKE_ENGINE_FRAME_SAMPLES):0;
    unsigned zc=onset_floor && power>=5U*onset_floor && power>=36U*36U && power<780U*780U?
                question_shape(samples,energy):0;
    bool accent=zc && question_accent(samples,power);
    bool started = false;
    bool timed_out = false;
    state_lock();
    finish_detection_locked(retry);
    if (s_state.state == WAKE_ENGINE_STATE_WAIT_SPEECH && s_state.generation == owner) {
        s_state.wait_samples += (uint32_t)sample_count;
        if (above) {
            s_state.first_speech_frames++;
        } else {
            s_state.first_speech_frames = 0;
        }
        s_state.local_input=false;
        bool start = s_state.first_speech_frames >= FIRST_SPEECH_FRAMES;
        /* Only the first six seconds after a protected ACK, never automatic
         * follow-ups. Decay alone is not speech. Require two rises or a strong gap.
         * The original strong path always wins on its original frame. */
        if (!start && s_state.after_ack && s_state.wait_samples <= 96000U) {
            if (voiced && noise_sum) WDIAG_INC(s_diag_voiced_frames);
            bool good = voiced && noise_sum && noise_sum <= 130U * 130U * sample_count &&
                        energy >= 260U * 260U * sample_count && energy >= noise_sum * 9U;
            uint64_t prev = s_state.previous_energy;
            bool rise = good && prev && energy * 2U >= prev * 3U;
            s_state.previous_energy = good ? energy : 0;
            s_state.voice_bits = ((s_state.voice_bits << 1) | good) & RECENT_MASK;
            s_state.rise_bits = ((s_state.rise_bits << 1) | rise) & 0x1ffU;
            s_state.strong_bits = ((s_state.strong_bits << 1) | (above && good)) & RECENT_MASK;
            uint32_t gaps = s_state.voice_bits ^ RECENT_MASK;
            uint32_t rises = s_state.rise_bits;
            bool renewed = (rises & 0x1fU) && (rises & (rises - 1U));
            start = good && s_state.wait_samples >= FIRST_SPEECH_FRAMES * sample_count &&
                    (gaps & (gaps - 1U)) == 0 && (renewed ||
                    (s_state.strong_bits == s_state.voice_bits && (gaps & 0x1feU)));
            bool rising = far && s_state.far_previous && energy*5 >= 7*s_state.far_previous;
            s_state.far_previous = far ? energy : 0;
            s_state.far_activity = ((s_state.far_activity<<1) | far) & RECENT_MASK;
            s_state.far_rises = ((s_state.far_rises<<1) | rising) & 0x1ffU;
            uint32_t changes = s_state.far_rises;
            if (!start && far && s_state.wait_samples >= FIRST_SPEECH_FRAMES * sample_count &&
                (changes & 0x1fU) && (changes & (changes-1U)) &&
                __builtin_popcount(s_state.far_activity)>=6) {
                start = true;
                s_state.far_input = true;
            }
        }
        if(question && s_state.after_ack && s_state.wait_samples<=96000U){
            bool local=question_onset_locked(power,zc,accent);
            if(local && !start) start=true;
            if(start && s_state.wait_samples>=35U*WAKE_ENGINE_FRAME_SAMPLES &&
               s_state.local_floor && s_state.local_floor<=120U*120U &&
               s_state.first_speech_frames<FIRST_SPEECH_FRAMES)
                s_state.local_input=true;
        }
        if (start) {
            if (s_state.first_speech_frames < FIRST_SPEECH_FRAMES)
                WDIAG_INC(s_diag_soft_starts);
            /* Only retry-eligible silence, not ordinary immediate speech,
             * not playback, key, continuation or unreleased ACK audio. */
            s_state.followup_left = retry && s_segmented_input ? 140U : 0U;
            tail_reset_locked();
            if (retry_hit && s_state.followup_left) {
                WDIAG_INC(s_diag_model_hits);
                s_state.events |= WAKE_ENGINE_EVENT_MODEL_HIT;
                s_state.retry_remaining=TAIL_CONFIRM_MAX_FRAMES;
                s_state.retry_quiet=0;
            }
            s_state.after_ack = false;
            s_state.retry_wake = false;
            s_state.state = WAKE_ENGINE_STATE_UPLOADING;
            if (s_state.generation == 0U) {
                s_state.begin_pending = true;
                s_state.pending_ticket=next_pending_ticket_locked();s_state.unbound_cancel_requested=false;
            }
            s_state.upload_samples =
                FIRST_SPEECH_FRAMES * WAKE_ENGINE_FRAME_SAMPLES;
            s_state.events |= WAKE_ENGINE_EVENT_SPEECH_START;
            started = true;
        } else if (s_state.wait_samples >= NO_SPEECH_SAMPLES &&
                   !(retry && (s_state.retry_remaining ||
                     (retry_hit && s_state.wait_samples == NO_SPEECH_SAMPLES)))) {
            /* Do not drop an already recognized keyword in the last 80 ms.
             * A missed tail cannot renew the 60-second deadline. */
            s_state.state = WAKE_ENGINE_STATE_IDLE;
            s_state.retry_wake = false;
            s_state.mode = WAKE_ENGINE_MODE_NONE;
            s_state.events |= WAKE_ENGINE_EVENT_NO_SPEECH_TIMEOUT |
                              WAKE_ENGINE_EVENT_SESSION_TIMEOUT;
            s_state.begin_pending = false;
            if (s_state.generation != 0) {
                s_state.stop_pending = true;
                s_state.stop_generation = s_state.generation;
                s_state.stop_cancel_round = false;
            }
            timed_out = true;
        } else if (retry && !s_state.cancel_round && !s_state.begin_pending) {
            /* Keep tracking the normal 100 ms gate during a retry tail.
             * No capture, lease, ACK or timer reset on a tentative hit. */
            if (retry_hit) {
                WDIAG_INC(s_diag_model_hits);
                s_state.events |= WAKE_ENGINE_EVENT_MODEL_HIT;
                s_state.retry_remaining = TAIL_CONFIRM_MAX_FRAMES;
                s_state.retry_quiet = 0;
            } else if (s_state.retry_remaining) {
                s_state.retry_remaining--;
                const unsigned low = SPEECH_THRESHOLD / 3;
                s_state.retry_quiet = energy < low * low * sample_count ?
                                      s_state.retry_quiet + 1U : 0;
                if (s_state.retry_quiet >= TAIL_CONFIRM_LOW_FRAMES) {
                    /* Preserve the confirmed quiet tail, not the retry
                     * keyword. A following ACK overlap keeps its onset. */
                    pre_roll_lock();
                    size_t keep = TAIL_CONFIRM_LOW_FRAMES * WAKE_ENGINE_FRAME_SAMPLES;
                    if (s_pre_count > keep) {
                        s_pre_read = (s_pre_read + s_pre_count - keep) % WAKE_ENGINE_PRE_ROLL_SAMPLES;
                        s_pre_count = keep;
                    }
                    pre_roll_unlock();
                    s_state.retry_wake = false;
                    s_state.retry_remaining = 0;
                    s_state.state = WAKE_ENGINE_STATE_ACK_PLAYING;
                    s_state.ack_pending = s_state.ack_protected = true;
                    if (owner) {
                        s_state.repeated_ack = true;
                    } else {
                        s_state.begin_pending = true;
                        s_state.pending_ticket = next_pending_ticket_locked();
                    }
                    s_state.events |= WAKE_ENGINE_EVENT_TRIGGERED;
                }
            }
        }
    }
    state_unlock();
    if (started) {
        trim_pre_roll_for_upload();
    } else if (timed_out) {
        clear_pre_roll();
    }
    return WAKE_ENGINE_ROUTE_DROP;
}

wake_engine_state_t wake_engine_state(void)
{
    state_lock();
    wake_engine_state_t state = s_state.state;
    state_unlock();
    return state;
}

wake_engine_trigger_mode_t wake_engine_trigger_mode(void)
{
    state_lock();
    wake_engine_trigger_mode_t mode = s_state.mode;
    state_unlock();
    return mode;
}

uint32_t wake_engine_generation(void)
{
    state_lock();
    uint32_t generation = s_state.generation;
    state_unlock();
    return generation;
}

uint64_t wake_engine_sample_index(void)
{
    state_lock();
    uint64_t sample_index = s_sample_index;
    state_unlock();
    return sample_index;
}

uint32_t wake_engine_take_events(void)
{
    state_lock();
    uint32_t events = s_state.events;
    s_state.events = 0;
    state_unlock();
    return events;
}

bool wake_engine_capture_begin_pending(void)
{
    state_lock();
    bool pending = (s_state.state == WAKE_ENGINE_STATE_WAKE_TAIL_CONFIRM ||
                    s_state.state == WAKE_ENGINE_STATE_ACK_PLAYING ||
                    s_state.state == WAKE_ENGINE_STATE_WAIT_SPEECH ||
                    s_state.state == WAKE_ENGINE_STATE_UPLOADING) &&
                   s_state.mode == WAKE_ENGINE_MODE_WAKE &&
                   s_state.begin_pending;
    state_unlock();
    return pending;
}

bool wake_engine_bind_capture(uint32_t generation)
{
    bool bound = false;
    state_lock();
    if (generation != 0 && s_state.mode == WAKE_ENGINE_MODE_WAKE &&
        (s_state.state == WAKE_ENGINE_STATE_WAKE_TAIL_CONFIRM ||
         s_state.state == WAKE_ENGINE_STATE_ACK_PLAYING ||
         s_state.state == WAKE_ENGINE_STATE_WAIT_SPEECH ||
         s_state.state == WAKE_ENGINE_STATE_UPLOADING) &&
        s_state.begin_pending && s_state.generation == 0) {
        s_state.generation = generation;
        s_state.pending_ticket=0;s_state.unbound_cancel_requested=false;
        s_state.begin_pending = false;
        bound = true;
    }
    state_unlock();
    return bound;
}

bool wake_engine_take_ack_request(uint32_t *generation)
{
    if (generation == NULL) {
        return false;
    }
    state_lock();
    bool pending = s_state.state == WAKE_ENGINE_STATE_ACK_PLAYING &&
                   s_state.mode == WAKE_ENGINE_MODE_WAKE &&
                   !s_state.begin_pending && s_state.generation != 0 &&
                   s_state.ack_pending;
    if (pending) {
        *generation = s_state.generation;
        s_state.ack_pending = false;
    }
    state_unlock();
    return pending;
}

bool wake_engine_ack_protected(uint32_t generation)
{
    state_lock();
    bool active = generation != 0 && s_state.generation == generation &&
                  s_state.mode == WAKE_ENGINE_MODE_WAKE && s_state.ack_protected;
    state_unlock();
    return active;
}

/* Playback task publishes completion only. The PCM producer owns buffer cleanup. */
void wake_engine_ack_playback_done(uint32_t generation)
{
    state_lock();
    if (generation != 0 && s_state.generation == generation && s_state.ack_protected) {
        s_state.ack_protected = false;
        s_state.ack_completion_pending = true;
    }
    state_unlock();
}

bool wake_engine_ack_completion_pending(uint32_t generation)
{
    state_lock();
    bool pending = generation != 0 && s_state.generation == generation &&
                   s_state.ack_completion_pending;
    state_unlock();
    return pending;
}

/* PCM producer only, after the entire AEC batch has entered pre-roll.
 * Admission keeps the available onset; subsequent PCM goes to the existing V2 store. */
bool wake_engine_note_ack_speech(uint32_t generation)
{
    bool accepted = false;
    state_lock();
    if (generation != 0 && s_state.generation == generation &&
        s_state.mode == WAKE_ENGINE_MODE_WAKE && !s_state.ack_speech_detected &&
        (s_state.ack_protected || s_state.ack_completion_pending) &&
        s_state.state == WAKE_ENGINE_STATE_ACK_PLAYING && !s_state.cancel_round) {
        s_state.ack_speech_detected = true;
        s_state.state = WAKE_ENGINE_STATE_UPLOADING;
        s_state.events |= WAKE_ENGINE_EVENT_SPEECH_START;
        accepted = true;
    }
    state_unlock();
    return accepted;
}

/* PCM producer only. Never reset an already admitted input or its endpoint. */
bool wake_engine_ack_complete(uint32_t generation)
{
    bool completed = false, empty = false;
    state_lock();
    if (generation != 0 && s_state.generation == generation &&
        s_state.mode == WAKE_ENGINE_MODE_WAKE &&
        (s_state.ack_protected || s_state.ack_completion_pending)) {
        s_state.ack_protected = false;
        s_state.ack_completion_pending = false;
        s_state.ack_pending = false;
        empty = !s_state.ack_speech_detected &&
                s_state.state == WAKE_ENGINE_STATE_ACK_PLAYING;
        if (empty) {
            s_state.after_ack = true;
            s_state.local_floor=s_state.local_prev=s_state.local_bits=0;
            s_state.local_rise=s_state.local_fall=s_state.local_shape=0;
            s_state.local_zc=s_state.local_accent=0;
            s_state.local_input=false;
            s_state.voice_bits = s_state.rise_bits = s_state.strong_bits = 0;
            s_state.previous_energy = 0;
            s_state.far_input = false;
            s_state.far_previous = s_state.far_activity = s_state.far_rises = 0;
            s_state.state = WAKE_ENGINE_STATE_WAIT_SPEECH;
            s_state.first_speech_frames = 0;
            s_state.wait_samples = 0;
        }
        s_state.events |= WAKE_ENGINE_EVENT_ACK_COMPLETE;
        completed = true;
    }
    state_unlock();
    if (empty) { clear_pre_roll(); clear_hold(); clear_backlog(); }
    return completed;
}

void wake_engine_begin_key(uint32_t generation)
{
    if (generation == 0) {
        return;
    }
    state_lock();
    bool interrupted_wake = s_state.mode == WAKE_ENGINE_MODE_WAKE &&
                            s_state.state != WAKE_ENGINE_STATE_IDLE;
    s_state.state = WAKE_ENGINE_STATE_UPLOADING;
    s_state.followup_left=s_state.retry_remaining=0;
    s_state.mode = WAKE_ENGINE_MODE_KEY;
    s_state.generation = generation;
    s_state.pending_ticket=0;s_state.unbound_cancel_requested=false;
    s_state.begin_pending = false;
    s_state.ack_pending = false;
    s_state.ack_protected = false;
    s_state.ack_completion_pending = false;
    s_state.ack_speech_detected = false;
    s_state.tail_low_frames = 0;
    s_state.tail_total_frames = 0;
    s_state.first_speech_frames = 0;
    s_state.wait_samples = 0;
    s_state.end_low_frames = 0;
    s_state.end_pending = false;
    s_state.end_window_samples = 0;
    s_state.recovery_high_frames = 0;
    s_state.hold_flush_ready = false;
    s_state.cancel_round = false;
    s_state.upload_samples = 0;
    s_state.duration_stop_set = false;
    s_state.stop_pending = false;
    s_state.events = interrupted_wake
                         ? WAKE_ENGINE_EVENT_CANCELLED_BY_KEY
                         : 0U;
    state_unlock();
    clear_pre_roll();
    clear_hold();
    clear_backlog();
}

bool wake_engine_wait_candidate(uint32_t generation)
{
    state_lock();
    bool ok=generation!=0 && s_state.generation==generation &&
        s_state.state==WAKE_ENGINE_STATE_UPLOADING;
    if(ok && s_state.mode==WAKE_ENGINE_MODE_WAKE) {
        s_state.state=WAKE_ENGINE_STATE_WAIT_SPEECH;
        s_state.followup_left=s_state.retry_remaining=0;
        s_state.first_speech_frames=0;s_state.wait_samples=0;
        s_state.end_low_frames=0;s_state.end_pending=false;
        s_state.end_window_samples=0;s_state.recovery_high_frames=0;
    }
    state_unlock();
    if(ok){clear_pre_roll();clear_hold();}
    return ok;
}

bool wake_engine_mark_playing(uint32_t generation)
{
    bool changed = false;
    state_lock();
    if (generation != 0 && s_state.generation == generation &&
        (s_state.state == WAKE_ENGINE_STATE_UPLOADING ||
         (s_segmented_input && s_state.state == WAKE_ENGINE_STATE_WAIT_SPEECH))) {
        s_state.state = WAKE_ENGINE_STATE_PLAYING;
        changed = true;
    }
    state_unlock();
    return changed;
}

bool wake_engine_admit_output(uint32_t generation,bool (*admit)(void *),void *context)
{
    state_lock();
    bool eligible=generation && s_state.generation==generation && !s_state.cancel_round &&
        (s_state.state==WAKE_ENGINE_STATE_WAIT_SPEECH ||
         (s_state.mode==WAKE_ENGINE_MODE_KEY && s_state.state==WAKE_ENGINE_STATE_UPLOADING));
    bool accepted=eligible && admit && admit(context);
    state_unlock();return accepted;
}
int wake_engine_commit_output(uint32_t generation,bool success)
{
    state_lock();
    int result=0;
    if(generation && s_state.generation==generation) {
        if(s_state.mode==WAKE_ENGINE_MODE_WAKE && s_state.state==WAKE_ENGINE_STATE_UPLOADING) {
            s_state.deferred_input=true;result=2;
        }else if(success && (s_state.state==WAKE_ENGINE_STATE_WAIT_SPEECH ||
                              s_state.state==WAKE_ENGINE_STATE_UPLOADING)) {
            s_state.state=WAKE_ENGINE_STATE_PLAYING;result=1;
        }
    }
    state_unlock();return result;
}
bool wake_engine_defer_input(uint32_t generation)
{
    state_lock();
    bool ok=generation && s_state.generation==generation &&
        s_state.state==WAKE_ENGINE_STATE_UPLOADING && s_state.mode==WAKE_ENGINE_MODE_WAKE;
    if(ok)s_state.deferred_input=true;
    state_unlock();return ok;
}
bool wake_engine_restart_deferred_input(uint32_t generation)
{
    state_lock();
    bool ok=generation && s_state.generation==generation && s_state.deferred_input;
    if(ok) {
        s_state.state=WAKE_ENGINE_STATE_UPLOADING;
        s_state.generation=0;s_state.begin_pending=true;s_state.deferred_input=false;
        s_state.pending_ticket=next_pending_ticket_locked();s_state.unbound_cancel_requested=false;
        s_state.cancel_round=false;s_state.stop_pending=false;s_state.end_pending=false;
        s_state.end_low_frames=0;s_state.upload_samples=0;s_state.duration_stop_set=false;
        s_state.events|=WAKE_ENGINE_EVENT_BARGE_IN;
    }
    state_unlock();return ok;
}
bool wake_engine_note_barge_in(uint32_t generation)
{
    bool accepted = false;

    state_lock();
    if (generation != 0U && generation == s_state.generation &&
        s_state.mode == WAKE_ENGINE_MODE_WAKE &&
        s_state.state == WAKE_ENGINE_STATE_PLAYING) {
        s_state.state = WAKE_ENGINE_STATE_UPLOADING;
        s_state.generation = 0U;
        s_state.begin_pending = true;
        s_state.pending_ticket=next_pending_ticket_locked();s_state.unbound_cancel_requested=false;
        s_state.ack_pending = false;
        s_state.first_speech_frames = 0U;
        s_state.wait_samples = 0U;
        s_state.stop_pending = false;
        s_state.stop_generation = 0U;
        s_state.stop_cancel_round = false;
        s_state.end_low_frames = 0U;
        s_state.end_pending = false;
        s_state.end_window_samples = 0U;
        s_state.recovery_high_frames = 0U;
        s_state.hold_flush_ready = false;
        s_state.cancel_round = false;
        s_state.upload_samples = 0U;
        s_state.duration_stop_set = false;
        s_state.events |= WAKE_ENGINE_EVENT_BARGE_IN;
        accepted = true;
    }
    state_unlock();

    if (accepted) {
        trim_pre_roll_for_upload();
        clear_hold();
        clear_backlog();
    }
    return accepted;
}

bool wake_engine_finish_round(uint32_t generation, bool keep_session)
{
    bool finished = false;
    state_lock();
    if (generation != 0 && s_state.generation == generation) {
        const bool rearm = keep_session &&
                           s_state.mode == WAKE_ENGINE_MODE_WAKE;
#ifndef WAKE_ENGINE_HOST_TEST
        if (s_retry_inflight) {
            s_retry_erase = true;
        } else if (s_wakenet_input != NULL) {
            s_wakenet_input_count = 0;
            memset(s_wakenet_input, 0, s_wakenet_chunk_samples * sizeof(int16_t));
        }
#endif
        bool after_play = s_state.state == WAKE_ENGINE_STATE_PLAYING;
        /* Do not publish the next capture until all old data is gone.
         * No buffer owner acquires the state mutex while holding a buffer. */
        clear_pre_roll();
        clear_hold();
        clear_backlog();
        memset(&s_state, 0, sizeof(s_state));
        if (rearm) {
            s_state.retry_wake = true;
            s_state.after_play = after_play;
            s_state.state = WAKE_ENGINE_STATE_WAIT_SPEECH;
            s_state.mode = WAKE_ENGINE_MODE_WAKE;
            s_state.events = WAKE_ENGINE_EVENT_SESSION_REARMED;
        }
        finished = true;
    }
    state_unlock();
    return finished;
}

void wake_engine_note_capture_samples(uint32_t generation,
                                      size_t sample_count)
{
    state_lock();
    s_sample_index += sample_count;
    bool current = generation != 0 && s_state.generation == generation &&
                   s_state.state == WAKE_ENGINE_STATE_UPLOADING;
    state_unlock();
    if (current) {
        account_upload_samples(sample_count);
    }
}

void wake_engine_report_capture_overflow(uint32_t generation)
{
    state_lock();
    if (generation != 0 && s_state.generation == generation &&
        s_state.state == WAKE_ENGINE_STATE_UPLOADING) {
        s_state.stop_pending = true;
        s_state.stop_generation = generation;
        s_state.stop_cancel_round = true;
        s_state.cancel_round = true;
        s_state.events |= WAKE_ENGINE_EVENT_BUFFER_OVERFLOW;
    }
    state_unlock();
}

void wake_engine_cancel_key_capture(uint32_t generation)
{
    bool cancelled = false;
    state_lock();
    if (generation != 0 && s_state.generation == generation &&
        s_state.mode == WAKE_ENGINE_MODE_KEY) {
        s_state.state = WAKE_ENGINE_STATE_IDLE;
        s_state.mode = WAKE_ENGINE_MODE_NONE;
        s_state.generation = 0;
        s_state.cancel_round = false;
        cancelled = true;
    }
    state_unlock();
    if (cancelled) {
        clear_pre_roll();
        clear_hold();
        clear_backlog();
    }
}

bool wake_engine_take_stop_request(uint32_t *generation, bool *cancel_round)
{
    if (generation == NULL || cancel_round == NULL) {
        return false;
    }
    state_lock();
    bool pending = s_state.stop_pending;
    if (pending) {
        *generation = s_state.stop_generation;
        *cancel_round = s_state.stop_cancel_round;
        s_state.stop_pending = false;
        s_state.stop_generation = 0;
        s_state.stop_cancel_round = false;
    }
    state_unlock();
    return pending;
}

void wake_engine_set_backlog(uint32_t generation, size_t ring_pending,
                             size_t in_flight_bytes, size_t framing_pending)
{
    if (generation == 0) {
        return;
    }
    state_lock();
    bool current = s_state.generation == generation &&
                   s_state.state == WAKE_ENGINE_STATE_UPLOADING;
    state_unlock();
    if (!current) {
        return;
    }
    backlog_lock();
    s_backlog.generation = generation;
    s_backlog.ring_pending = ring_pending;
    s_backlog.in_flight_bytes = in_flight_bytes;
    s_backlog.framing_pending = framing_pending;
    backlog_unlock();
}

void wake_engine_set_ring_pending(uint32_t generation, size_t ring_pending)
{
    if (generation == 0) {
        return;
    }
    state_lock();
    bool current = s_state.generation == generation &&
                   s_state.state == WAKE_ENGINE_STATE_UPLOADING;
    state_unlock();
    if (!current) {
        return;
    }
    backlog_lock();
    s_backlog.generation = generation;
    s_backlog.ring_pending = ring_pending;
    backlog_unlock();
}

void wake_engine_set_transport_backlog(uint32_t generation,
                                       size_t in_flight_bytes,
                                       size_t framing_pending)
{
    if (generation == 0) {
        return;
    }
    state_lock();
    bool current = s_state.generation == generation &&
                   s_state.state == WAKE_ENGINE_STATE_UPLOADING;
    state_unlock();
    if (!current) {
        return;
    }
    backlog_lock();
    s_backlog.generation = generation;
    s_backlog.in_flight_bytes = in_flight_bytes;
    s_backlog.framing_pending = framing_pending;
    backlog_unlock();
}

bool wake_engine_should_cancel(uint32_t generation)
{
    if (generation == 0) {
        return true;
    }
    state_lock();
    bool cancel = s_state.generation != generation || s_state.cancel_round;
    state_unlock();
    return cancel;
}

size_t wake_engine_read_pre_roll(int16_t *samples, size_t max_samples,
                                 uint32_t generation)
{
    if (samples == NULL || max_samples == 0 || generation == 0) {
        return 0;
    }
    state_lock();
    bool allowed = s_state.state == WAKE_ENGINE_STATE_UPLOADING &&
                   s_state.mode == WAKE_ENGINE_MODE_WAKE &&
                   s_state.generation == generation;
    state_unlock();
    if (!allowed) {
        return 0;
    }

    pre_roll_lock();
    size_t copied = 0;
    while (copied < max_samples && s_pre_count > 0) {
        samples[copied++] = s_pre_roll[s_pre_read];
        s_pre_roll[s_pre_read] = 0;
        s_pre_read = (s_pre_read + 1U) % WAKE_ENGINE_PRE_ROLL_SAMPLES;
        s_pre_count--;
    }
    pre_roll_unlock();
    return copied;
}

size_t wake_engine_read_hold(int16_t *samples, size_t max_samples,
                             uint32_t generation)
{
    if (samples == NULL || max_samples == 0 || generation == 0) {
        return 0;
    }
    state_lock();
    bool allowed = s_state.state == WAKE_ENGINE_STATE_UPLOADING &&
                   s_state.mode == WAKE_ENGINE_MODE_WAKE &&
                   s_state.generation == generation &&
                   s_state.hold_flush_ready;
    state_unlock();
    if (!allowed) {
        return 0;
    }

    hold_lock();
    size_t copied = 0;
    while (copied < max_samples && s_hold_count > 0) {
        samples[copied++] = s_hold[s_hold_read];
        s_hold[s_hold_read] = 0;
        s_hold_read = (s_hold_read + 1U) % WAKE_ENGINE_HOLD_SAMPLES;
        s_hold_count--;
    }
    bool empty = s_hold_count == 0;
    hold_unlock();
    if (empty) {
        state_lock();
        if (s_state.generation == generation) {
            s_state.hold_flush_ready = false;
        }
        state_unlock();
    }
    return copied;
}

void wake_response_progress_init(wake_response_progress_t *progress,
                                 int64_t now_us)
{
    if (progress != NULL) {
        progress->last_progress_us = now_us;
    }
}

wake_response_result_t wake_response_classify(
    wake_response_progress_t *progress, int read_result, int eagain_result,
    bool protocol_complete, int64_t now_us)
{
    if (progress == NULL) {
        return WAKE_RESPONSE_HARD_ERROR;
    }
    if (read_result > 0) {
        progress->last_progress_us = now_us;
        return WAKE_RESPONSE_DATA;
    }
    if (read_result == eagain_result) {
        return now_us - progress->last_progress_us >= RESPONSE_NO_PROGRESS_US
                   ? WAKE_RESPONSE_TIMEOUT
                   : WAKE_RESPONSE_AGAIN;
    }
    if (read_result == 0) {
        return protocol_complete ? WAKE_RESPONSE_COMPLETE_EOF
                                 : WAKE_RESPONSE_TRUNCATED_EOF;
    }
    return WAKE_RESPONSE_HARD_ERROR;
}

bool wake_engine_unbound_request(uint64_t *ticket)
{
    if(ticket==NULL)return false;
    state_lock();
    bool pending=s_state.mode==WAKE_ENGINE_MODE_WAKE && s_state.generation==0 &&
        s_state.begin_pending && !s_state.unbound_cancel_requested &&
        (s_state.state==WAKE_ENGINE_STATE_WAKE_TAIL_CONFIRM ||
         s_state.state==WAKE_ENGINE_STATE_ACK_PLAYING ||
         s_state.state==WAKE_ENGINE_STATE_WAIT_SPEECH ||
         s_state.state==WAKE_ENGINE_STATE_UPLOADING);
    *ticket=pending?s_state.pending_ticket:0;
    state_unlock();return pending;
}
bool wake_engine_cancel_unbound(uint64_t ticket)
{
    if(!ticket)return false;
    state_lock();
    bool requested=s_state.pending_ticket==ticket && s_state.generation==0 &&
        s_state.mode==WAKE_ENGINE_MODE_WAKE && s_state.begin_pending &&
        !s_state.unbound_cancel_requested &&
        (s_state.state==WAKE_ENGINE_STATE_WAKE_TAIL_CONFIRM ||
         s_state.state==WAKE_ENGINE_STATE_ACK_PLAYING ||
         s_state.state==WAKE_ENGINE_STATE_WAIT_SPEECH ||
         s_state.state==WAKE_ENGINE_STATE_UPLOADING);
    if(requested){s_state.unbound_cancel_requested=true;s_state.begin_pending=false;s_state.ack_pending=false;}
    state_unlock();return requested;
}

#ifdef VOICE_WAKE_DIAGNOSTICS
bool wake_engine_diag_snapshot(wake_engine_diag_t *out)
{
    if(out==NULL)return false;
    memset(out,0,sizeof(*out));
    out->available=wake_engine_available()?1U:0U;
    out->frames=__atomic_load_n(&s_diag_frames,__ATOMIC_RELAXED);
    out->voiced_frames=__atomic_load_n(&s_diag_voiced_frames,__ATOMIC_RELAXED);
    out->soft_starts=__atomic_load_n(&s_diag_soft_starts,__ATOMIC_RELAXED);
    out->detect_calls=__atomic_load_n(&s_diag_detect_calls,__ATOMIC_RELAXED);
    out->model_hits=__atomic_load_n(&s_diag_model_hits,__ATOMIC_RELAXED);
#ifndef WAKE_ENGINE_HOST_TEST
    if(s_state_lock==NULL || xSemaphoreTake(s_state_lock,0)!=pdTRUE)return false;
#endif
    out->state=s_state.state;out->mode=s_state.mode;out->generation=s_state.generation;
    out->pending=s_state.begin_pending;out->ack_pending=s_state.ack_pending;
    out->cancelled=s_state.cancel_round;out->sample_low=(uint32_t)s_sample_index;out->valid=1U;
#ifndef WAKE_ENGINE_HOST_TEST
    xSemaphoreGive(s_state_lock);
#endif
    return true;
}
#endif
