static caption_signal_t sig={true,true,false,false};
static int mode,online;
void box_scene_init(void){if(!locked || usedobj)bad++;}
void box_scene_update(box_scene_mode_t m,bool wifi,bool service){ticks++;mode=m;online=2*wifi+service;if(!locked)bad++;}
caption_signal_t caption_voice_signal(void){return sig;}
API void signal_ui(int bits){sig=(caption_signal_t){bits&1,bits&2,bits&4,bits&8};}
API int scene(void){return mode;}
API int flags(void){return online;}
API void prepare_ui(unsigned g,unsigned r){caption_ui_prepare(g,r);}
API void played(unsigned g,unsigned r,unsigned f){caption_ui_played(g,r,f);}
API int enqueue(unsigned g,unsigned r,unsigned f,char *s,int n){return caption_ui_enqueue(g,r,f,s,n);}
API void end_ui(unsigned g,unsigned r,int normal){caption_ui_end(g,r,normal);}
API void input_ui(void){caption_ui_input();}
API void ack_ui(unsigned g,char *s){caption_ui_ack(g,s);}
API void search_ui(unsigned g,unsigned r,int active){caption_ui_search(g,r,active,0);}
API int dropped(void){return state.dropped;}
API int pending(void){return state.count;}


API void search_at(unsigned g,unsigned r,int active,unsigned f){caption_ui_search(g,r,active,f);}
