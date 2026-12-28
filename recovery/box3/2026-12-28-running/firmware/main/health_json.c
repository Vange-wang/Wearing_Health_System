#include "health_json.h"
#include "cJSON.h"
#include <stdint.h>
#include <stdbool.h>
#include <string.h>

static bool text_is(const cJSON *object,const char *key,const char *expected)
{
    const cJSON *item=cJSON_GetObjectItemCaseSensitive(object,key);
    return cJSON_IsString(item) && !strcmp(item->valuestring,expected);
}

/* Only an explicit Edge background probe timeout. Never promote malformed,
 * unauthenticated or incomplete service health to a ready state. */
static bool probe_timeout(const cJSON *root)
{
    const cJSON *providers=cJSON_GetObjectItemCaseSensitive(root,"providers");
    const cJSON *tts=cJSON_GetObjectItemCaseSensitive(providers,"tts");
    const cJSON *asr=cJSON_GetObjectItemCaseSensitive(providers,"asr");
    const cJSON *llm=cJSON_GetObjectItemCaseSensitive(providers,"llm");
    return cJSON_IsTrue(cJSON_GetObjectItemCaseSensitive(root,"process_alive")) &&
        cJSON_IsFalse(cJSON_GetObjectItemCaseSensitive(root,"ready")) &&
        text_is(root,"status","unavailable") && text_is(root,"reason","provider_not_ready") &&
        cJSON_IsTrue(cJSON_GetObjectItemCaseSensitive(asr,"initialized")) &&
        cJSON_IsTrue(cJSON_GetObjectItemCaseSensitive(llm,"initialized")) &&
        cJSON_IsTrue(cJSON_GetObjectItemCaseSensitive(tts,"initialized")) &&
        text_is(tts,"active_engine","edge") && text_is(tts,"last_failure_category","TimeoutError") &&
        cJSON_IsFalse(cJSON_GetObjectItemCaseSensitive(tts,"last_probe_ok")) &&
        cJSON_IsFalse(cJSON_GetObjectItemCaseSensitive(tts,"last_probe_event_ok"));
}

health_json_result_t health_json_status(const char *body,size_t length)
{
    if(!body||length==SIZE_MAX||memchr(body,0,length)!=NULL)return HEALTH_JSON_INVALID;
    cJSON *root=cJSON_ParseWithLengthOpts(body,length+1U,NULL,1);
    if(!cJSON_IsObject(root)){cJSON_Delete(root);return HEALTH_JSON_INVALID;}
    cJSON *protocol=cJSON_GetObjectItemCaseSensitive(root,"protocol");
    if(cJSON_IsString(protocol) && strcmp(protocol->valuestring,"voice-v2")==0) {
        bool ready=cJSON_IsTrue(cJSON_GetObjectItemCaseSensitive(root,"process_alive")) &&
            cJSON_IsTrue(cJSON_GetObjectItemCaseSensitive(root,"ready"));
        health_json_result_t status=ready?HEALTH_JSON_READY:
            (probe_timeout(root)?HEALTH_JSON_TTS_DEGRADED:HEALTH_JSON_NOT_READY);
        cJSON_Delete(root);return status;
    }
    cJSON *tts=cJSON_GetObjectItemCaseSensitive(root,"tts");
    cJSON *probe=cJSON_GetObjectItemCaseSensitive(tts,"last_probe_ok");
    cJSON *status=cJSON_GetObjectItemCaseSensitive(root,"status");
    cJSON *asr=cJSON_GetObjectItemCaseSensitive(root,"asr");
    cJSON *auth=cJSON_GetObjectItemCaseSensitive(root,"device_auth");
    int ok=cJSON_IsTrue(probe)&&cJSON_IsString(status)&&strcmp(status->valuestring,"ok")==0&&
      cJSON_IsString(asr)&&strcmp(asr->valuestring,"ready")==0&&
      cJSON_IsString(auth)&&strcmp(auth->valuestring,"ok")==0;
    cJSON_Delete(root);return ok?HEALTH_JSON_READY:HEALTH_JSON_NOT_READY;
}
