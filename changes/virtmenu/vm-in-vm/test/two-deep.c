#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <fcntl.h>
#include <unistd.h>
#include <errno.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <linux/vfio.h>
/* stands in for the inner VM: maps its memory for the device through VFIO, then lets the NVMe disk write into it */
#define DIE(m) do{printf("[V] FAIL %s: %s\n",m,strerror(errno));return 1;}while(0)
typedef volatile uint32_t r32; typedef volatile uint64_t r64;
static uint8_t *mem; static volatile uint8_t *bar;
#define SZ (256ul<<20)
struct q{uint32_t *sq; volatile uint32_t *cq; int id,t,h,ph;};
static int cmd(struct q*q,uint32_t op,uint32_t ns,uint64_t p1,uint64_t p2,uint32_t a,uint32_t b,uint32_t c){
  uint32_t*e=q->sq+q->t*16; memset(e,0,64); e[0]=op|(q->t<<16); e[1]=ns; memcpy(e+6,&p1,8); memcpy(e+8,&p2,8); e[10]=a;e[11]=b;e[12]=c;
  q->t=(q->t+1)%64; __sync_synchronize(); *(r32*)(bar+0x1000+8*q->id)=q->t;
  for(long i=0;i<20000;i++){ if((q->cq[q->h*4+3]>>16&1)==q->ph){int s=q->cq[q->h*4+3]>>17; if(++q->h==64){q->h=0;q->ph^=1;} *(r32*)(bar+0x1004+8*q->id)=q->h; return s;} usleep(1000);} return -1;}
int main(int c,char**v){ char p[200]; int cn=open("/dev/vfio/vfio",O_RDWR); snprintf(p,200,"/dev/vfio/%s",v[2]); int g=open(p,O_RDWR); if(g<0)DIE("group");
 if(ioctl(g,VFIO_GROUP_SET_CONTAINER,&cn))DIE("container"); if(ioctl(cn,VFIO_SET_IOMMU,VFIO_TYPE1v2_IOMMU))DIE("iommu");
 uint8_t*raw=mmap(0,SZ+(2<<20),PROT_READ|PROT_WRITE,MAP_PRIVATE|MAP_ANONYMOUS,-1,0); mem=(uint8_t*)(((uintptr_t)raw+(2<<20)-1)&~((2ul<<20)-1)); madvise(mem,SZ,MADV_HUGEPAGE); memset(mem,0xEE,SZ);
 FILE*f=fopen("/proc/self/smaps_rollup","r"); char l[200]; while(fgets(l,200,f)) if(strstr(l,"AnonHuge")) printf("[V] %s",l);
 uint64_t iova=strtoull(v[3],0,0); struct vfio_iommu_type1_dma_map m={sizeof m,VFIO_DMA_MAP_FLAG_READ|VFIO_DMA_MAP_FLAG_WRITE,(uintptr_t)mem,iova,SZ}; if(ioctl(cn,VFIO_IOMMU_MAP_DMA,&m))DIE("map");
 int d=ioctl(g,VFIO_GROUP_GET_DEVICE_FD,v[1]); if(d<0)DIE("device"); struct vfio_region_info r={.argsz=sizeof r,.index=0}; ioctl(d,VFIO_DEVICE_GET_REGION_INFO,&r);
 bar=mmap(0,0x2000,PROT_READ|PROT_WRITE,MAP_SHARED,d,r.offset); if(bar==MAP_FAILED)DIE("bar");
 struct vfio_region_info cf={.argsz=sizeof cf,.index=VFIO_PCI_CONFIG_REGION_INDEX}; ioctl(d,VFIO_DEVICE_GET_REGION_INFO,&cf); uint16_t x; pread(d,&x,2,cf.offset+4); x|=6; pwrite(d,&x,2,cf.offset+4);
 *(r32*)(bar+0x14)=0; for(int i=0;i<5000&&(*(r32*)(bar+0x1c)&1);i++)usleep(1000);
 memset(mem,0,0x10000); struct q a={(void*)mem,(void*)(mem+0x1000),0,0,0,1},b={(void*)(mem+0x2000),(void*)(mem+0x3000),1,0,0,1};
 *(r32*)(bar+0x24)=63|63<<16; *(r64*)(bar+0x28)=iova; *(r64*)(bar+0x30)=iova+0x1000; *(r32*)(bar+0x14)=6<<16|4<<20|1;
 for(int i=0;i<20000&&!(*(r32*)(bar+0x1c)&1);i++)usleep(1000); printf("[V] controller ready=%d\n",*(r32*)(bar+0x1c)&1);
 int s=cmd(&a,5,0,iova+0x3000,0,1|63<<16,1,0); int t=cmd(&a,1,0,iova+0x2000,0,1|63<<16,1|1<<16,0); printf("[V] queues %d %d\n",s,t); if(s||t)return 1;
 FILE*o=popen("md5sum","w"); int bad=0; size_t n=(8<<20)/8192;
 /* spread the pages over all of the memory, never next to each other */
 #define AT(k) (0x100000ul+((k)*30011ul%((SZ-0x100000)/4096))*4096)
 for(size_t i=0;i<n;i++) bad+=cmd(&b,2,1,iova+AT(2*i),iova+AT(2*i+1),i*16,0,15)!=0;
 fflush(stdout); for(size_t k=0;k<2*n;k++) fwrite(mem+AT(k),1,4096,o); printf("[V] commands failed=%d of %zu, sum follows\n",bad,n); fflush(stdout); pclose(o);
 long touched=0; static uint8_t used[SZ/4096]; for(size_t k=0;k<2*n;k++)used[AT(k)/4096]=1; for(size_t k=0x100;k<SZ/4096;k++) if(!used[k]) for(int j=0;j<4096;j+=512) if(mem[k*4096+j]!=0xEE){touched++;break;}
 printf("[V] pages written that nobody asked for: %ld\n",touched); return 0;}
