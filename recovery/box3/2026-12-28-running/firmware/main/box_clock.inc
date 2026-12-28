/* UTC+8 display only. No SNTP, wall clock writes, tasks or extra sockets. */
#include "box_clock.h"
#include <stdint.h>
#include <string.h>
#ifndef CLOCK_TEST
#ifdef RIVER_PREVIEW
static uint32_t uptime_seconds(void){return lv_tick_get()/1000U;}
#else
#include "esp_timer.h"
static uint32_t uptime_seconds(void){return (uint32_t)(esp_timer_get_time()/1000000);}
#endif
#endif
static uint32_t clock_offset,clock_last;
static unsigned month_length(unsigned y,unsigned m)
{
    static const uint8_t lengths[]={31,28,31,30,31,30,31,31,30,31,30,31};
    return lengths[m-1]+(m==2 && y%4==0);
}
static int pair_num(const char *s)
{
    return s[0]>='0' && s[0]<='9' && s[1]>='0' && s[1]<='9'?
        10*(s[0]-'0')+s[1]-'0':-1;
}
static const char weekdays[]="SatSunMonTueWedThuFri";
bool box_clock_sync(const char *s)
{
    if(!s || strlen(s)!=29 || memcmp(s+3,", ",2) || s[7]!=' ' || s[11]!=' ' ||
       memcmp(s+12,"20",2) || s[16]!=' ' || s[19]!=':' || s[22]!=':' || strcmp(s+25," GMT"))return false;
    int y=pair_num(s+14),d=pair_num(s+5),h=pair_num(s+17),mi=pair_num(s+20),sec=pair_num(s+23);
    unsigned m=1;
    while(m<=12 && memcmp(s+8,&"JanFebMarAprMayJunJulAugSepOctNovDec"[3*(m-1)],3))m++;
    if(y<20 || m>12 || d<1 || (unsigned)d>month_length(y,m) ||
       h<0 || h>23 || mi<0 || mi>59 || sec<0 || sec>59)return false;
    unsigned days=y*365+(y+3)/4+d-1;
    for(unsigned i=1;i<m;i++)days+=month_length(y,i);
    if(memcmp(s,weekdays+3*(days%7),3))return false;
    uint32_t now=uptime_seconds(),local=days*86400U+(h+8)*3600U+mi*60+sec;
    __atomic_store_n(&clock_offset,local-now,__ATOMIC_RELEASE);
    __atomic_store_n(&clock_last,now+1U,__ATOMIC_RELEASE);
    return true;
}
static uint32_t local_minutes(void)
{
    uint32_t last=__atomic_load_n(&clock_last,__ATOMIC_ACQUIRE);
    uint32_t now=uptime_seconds();
    if(!last || now+1U-last>86400U)return 0;
    return (now+__atomic_load_n(&clock_offset,__ATOMIC_ACQUIRE))/60U;
}
static void local_date(uint32_t minutes,unsigned *month,unsigned *day,unsigned *week)
{
    unsigned days=minutes/1440U,y=0,m=1;
    *week=(days+6)%7;
    while(days>=365U+(y%4==0)){days-=365U+(y%4==0);y++;}
    while(days>=month_length(y,m)){days-=month_length(y,m);m++;}
    *month=m;*day=days+1;
}

