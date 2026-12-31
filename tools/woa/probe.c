// SPDX-License-Identifier: BSD-2-Clause-Patent
// Cross-compiled ARM64 WinPE inventory. Only IOCTL queries, no writable disk handles.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <winioctl.h>
#include <stddef.h>

static BYTE layout[65536];
static char line[200], *pos;
static unsigned found;
static void add(const char *s)
{
	while (*s && pos < line + sizeof(line) - 1)
		*pos++ = *s++;
}
static void number(ULONGLONG x)
{
	if (x >= 10) number(x / 10);
	if (pos < line + sizeof(line) - 1) *pos++ = '0' + x % 10;
}
static void emit(void)
{
	DWORD n;
	add("\r\n");
	WriteFile(GetStdHandle(STD_OUTPUT_HANDLE), line, (DWORD)(pos - line), &n, NULL);
	pos = line;
}

static void inspect(DWORD i)
{
	DWORD n;
	DISK_GEOMETRY geo;
	PDRIVE_LAYOUT_INFORMATION_EX g = (PDRIVE_LAYOUT_INFORMATION_EX)layout;
	pos = line;
	add("\\\\.\\PhysicalDrive");
	number(i);
	*pos = 0;
	HANDLE h = CreateFileA(line, 0, FILE_SHARE_READ | FILE_SHARE_WRITE, NULL, OPEN_EXISTING, 0, NULL);
	if (h == INVALID_HANDLE_VALUE) return;
	if (!DeviceIoControl(h, IOCTL_DISK_GET_DRIVE_GEOMETRY, NULL, 0, &geo, sizeof(geo), &n, NULL) ||
	    n < sizeof(geo) || !geo.BytesPerSector) {
		add(" geometry error "); number(GetLastError()); emit();
		goto done;
	}
	add(" sector="); number(geo.BytesPerSector);
	if (!DeviceIoControl(h, IOCTL_DISK_GET_DRIVE_LAYOUT_EX, NULL, 0, layout, sizeof(layout), &n, NULL)) {
		add(" layout error "); number(GetLastError()); emit();
		goto done;
	}
	if (n < offsetof(DRIVE_LAYOUT_INFORMATION_EX, PartitionEntry) ||
	    g->PartitionStyle != PARTITION_STYLE_GPT ||
	    g->PartitionCount > (n - offsetof(DRIVE_LAYOUT_INFORMATION_EX, PartitionEntry)) / sizeof(PARTITION_INFORMATION_EX)) {
		add(" no usable GPT"); emit(); goto done;
	}
	add(" GPT partitions="); number(g->PartitionCount); emit();
	unsigned mask = 0;
	for (DWORD j = 0; j < g->PartitionCount; j++) {
		const PARTITION_INFORMATION_EX *p = &g->PartitionEntry[j];
		if (p->PartitionStyle != PARTITION_STYLE_GPT || !p->PartitionNumber) continue;
		const WCHAR *name = p->Gpt.Name;
		char ascii[37]; unsigned k;
		for (k=0; k<36 && name[k]; k++) ascii[k] = name[k] < 128 ? (char)name[k] : '?';
		ascii[k]=0;
		ULONGLONG first = p->StartingOffset.QuadPart / geo.BytesPerSector;
		ULONGLONG length = p->PartitionLength.QuadPart / geo.BytesPerSector;
		if (!lstrcmpA(ascii,"super") && first == 369388 && length == 3248198) mask |= 1;
		if (!lstrcmpA(ascii,"userdata") && first == 3617586 && length == 52428800) mask |= 2;
		if (!lstrcmpA(ascii,"macos_esp") && first == 56047616 && length == 262144) mask |= 4;
		if (!lstrcmpA(ascii,"macos_nvram") && first == 56309760 && length == 2048) mask |= 8;
		if (!lstrcmpA(ascii,"macos") && first == 56311808 && length == 67885051) mask |= 16;
		if (first < 369388 || !length) continue;
		add("  "); number(p->PartitionNumber); add(" "); add(ascii); add("  ");
		number(first);add(".."); number(first + length - 1); emit();
	}
	if (mask==31 && geo.BytesPerSector==4096 && g->PartitionCount==18) found++;
done:
	CloseHandle(h);
}
void entry(void)
{
	pos=line; add("OPD2413 - Windows PE ARM64 - read-only partition probe"); emit();
	for (DWORD i=0;i<64;i++) inspect(i);
	pos=line;
	if (found==1) add("MATCH: current Android + macOS geometry. No changes made.");
	else add("NO UNIQUE MATCH: take a photo of this screen. No changes made.");
	emit(); ExitProcess(found==1 ? 0 : 1);
}
