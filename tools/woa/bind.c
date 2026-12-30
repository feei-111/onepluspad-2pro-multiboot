// SPDX-License-Identifier: BSD-2-Clause-Patent
// Bind the three volumes selected by the installer. No disk number or persistent drive letters assumed.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <winioctl.h>
#include <stddef.h>

typedef struct {
    GUID id;
    GUID type;
    ULONGLONG first, bytes;
} volume;
typedef struct {
    char magic[8];
    GUID disk;
    volume parts[3];
} ticket;
_Static_assert(sizeof(ticket) == 168, "installer ticket layout");
static ticket expected = { .magic = "ERHWIN1" }, actual;
static union { DRIVE_LAYOUT_INFORMATION_EX g; BYTE data[65536]; } layout;
static DWORD target, numbers[3], count;
static char *letters[] = {"S:", "W:", "R:"};
static const WCHAR *names[] = {L"macos_esp", L"windows", L"winre"};

static int equal(const void *a, const void *b, DWORD n)
{
    for (DWORD i=0; i<n; i++)
        if (((const BYTE *)a)[i] != ((const BYTE *)b)[i]) return 0;
    return 1;
}
static char *decimal(char *s, DWORD x)
{
    if (x >= 10) s=decimal(s,x/10);
    *s++=(char)('0'+x%10);
    *s=0;
    return s;
}
static HANDLE open_path(char *name, DWORD access)
{
    return CreateFileA(name, access, FILE_SHARE_READ | FILE_SHARE_WRITE, NULL, OPEN_EXISTING, 0, NULL);
}
static void inspect(DWORD disk)
{
    char path[48]="\\\\.\\PhysicalDrive";
    decimal(path+sizeof("\\\\.\\PhysicalDrive")-1,disk);
    HANDLE h=open_path(path,0);
    DISK_GEOMETRY geo;
    DWORD bytes;
    if (h==INVALID_HANDLE_VALUE) return;
    DRIVE_LAYOUT_INFORMATION_EX *g=&layout.g;
    BOOL ok=DeviceIoControl(h,IOCTL_DISK_GET_DRIVE_GEOMETRY,NULL,0,&geo,sizeof(geo),&bytes,NULL) &&
        bytes >= sizeof(geo) && geo.BytesPerSector==4096 &&
        DeviceIoControl(h,IOCTL_DISK_GET_DRIVE_LAYOUT_EX,NULL,0,&layout,sizeof(layout),&bytes,NULL);
    CloseHandle(h);
    size_t header=offsetof(DRIVE_LAYOUT_INFORMATION_EX,PartitionEntry);
    if (!ok || bytes<header || g->PartitionStyle!=PARTITION_STYLE_GPT ||
        g->PartitionCount>(bytes-header)/sizeof(PARTITION_INFORMATION_EX) ||
        g->PartitionCount<20 || g->PartitionCount>22) return;

    DWORD index[3]={0,0,0};
    unsigned have=0;
    for (DWORD j=0;j<g->PartitionCount;j++) {
        PARTITION_INFORMATION_EX *p=&g->PartitionEntry[j];
        if (p->PartitionStyle!=PARTITION_STYLE_GPT || !p->PartitionNumber || p->Gpt.Name[35]) continue;
        if (!lstrcmpW(p->Gpt.Name,L"super") && p->StartingOffset.QuadPart==369388LL*4096 &&
            p->PartitionLength.QuadPart==3248198LL*4096) have |= 8;
        for (unsigned k=0;k<3;k++) {
            if (lstrcmpW(p->Gpt.Name,names[k])) continue;
            if (have & (1u<<k)) return;
            index[k]=j;
            have |= 1u<<k;
        }
    }
    if (have!=15) return;
    target=disk;
    expected.disk=g->Gpt.DiskId;
    for (unsigned k=0;k<3;k++) {
        PARTITION_INFORMATION_EX *p=&g->PartitionEntry[index[k]];
        numbers[k]=p->PartitionNumber;
        expected.parts[k].id=p->Gpt.PartitionId;
        expected.parts[k].type=p->Gpt.PartitionType;
        expected.parts[k].first=p->StartingOffset.QuadPart;
        expected.parts[k].bytes=p->PartitionLength.QuadPart;
    }
    count++;
}

static int match_volume(unsigned k, char letter)
{
	char drive[] = "\\\\.\\S:";
	drive[4] = letter;
	HANDLE h=open_path(drive,0);
	if (h==INVALID_HANDLE_VALUE) return 0;
	PARTITION_INFORMATION_EX p;
	DWORD n;
	volume *v=&expected.parts[k];
	BOOL ok=DeviceIoControl(h,IOCTL_DISK_GET_PARTITION_INFO_EX,NULL,0,&p,sizeof(p),&n,NULL);
	CloseHandle(h);
	return ok && n>=sizeof(p) && p.PartitionStyle==PARTITION_STYLE_GPT &&
		   equal(&p.Gpt.PartitionId,&v->id,sizeof(GUID)) && equal(&p.Gpt.PartitionType,&v->type,sizeof(GUID)) &&
		   p.StartingOffset.QuadPart==v->first && p.PartitionLength.QuadPart==v->bytes;
}

static int bind_volume(unsigned k)
{
    char path[64]="\\Device\\Harddisk";
    char *s=decimal(path+sizeof("\\Device\\Harddisk")-1,target);
    const char *suffix="\\Partition";
    while (*suffix) *s++=*suffix++;
    decimal(s,numbers[k]);
    return DefineDosDeviceA(DDD_RAW_TARGET_PATH,letters[k],path) && match_volume(k,letters[k][0]);
}

/* BCD partition elements contain the raw GPT GUIDs, regardless of the drive letter. */
static void hex_guid(char *out, const GUID *guid)
{
	const char *digits = "0123456789ABCDEF";
	const BYTE *p = (const BYTE *)guid;

	for (unsigned i = 0; i < sizeof(*guid); i++) {
		*out++ = digits[p[i] >> 4];
		*out++ = digits[p[i] & 15];
	}
}

void entry(void)
{
    for (DWORD i=0;i<64;i++) inspect(i);
    if (count!=1) ExitProcess(10);
    DWORD used=GetLogicalDrives();
    if (!used) ExitProcess(11);
    for (unsigned k=0;k<3;k++)
        if ((used & (1u<<(letters[k][0]-'A'))) || !bind_volume(k)) ExitProcess(20+k);
    HANDLE h=open_path("S:\\EFI\\erhai-installer\\deploy.bin",GENERIC_READ);
    DWORD n;
    if (h==INVALID_HANDLE_VALUE || GetFileSize(h,NULL)!=sizeof(actual) ||
        !ReadFile(h,&actual,sizeof(actual),&n,NULL) || n!=sizeof(actual)) ExitProcess(30);
    CloseHandle(h);
	if (!equal(&expected, &actual, sizeof(actual)))
		ExitProcess(31);

	/* The board RTC can start years before the media was built. */
	FILETIME now, built = { (DWORD)BUILD_TIME, (DWORD)(BUILD_TIME >> 32) };
	SYSTEMTIME utc;
	GetSystemTimeAsFileTime(&now);
	if (CompareFileTime(&now, &built) < 0 &&
	    (!FileTimeToSystemTime(&built, &utc) || !SetSystemTime(&utc)))
		ExitProcess(32);

	char ids[103] = "W: ";
	if ((used & (1u << ('C' - 'A'))) && match_volume(1, 'C'))
		ids[0] = 'C';
	hex_guid(ids + 3, &actual.disk);
	ids[35] = ' ';
	hex_guid(ids + 36, &actual.parts[0].id);
	ids[68] = ' ';
	hex_guid(ids + 69, &actual.parts[1].id);
	ids[101] = '\r';
	ids[102] = '\n';
	if (!WriteFile(GetStdHandle(STD_OUTPUT_HANDLE), ids, sizeof(ids), &n, NULL) ||
	    n != sizeof(ids))
		ExitProcess(33);
	ExitProcess(0);
}
