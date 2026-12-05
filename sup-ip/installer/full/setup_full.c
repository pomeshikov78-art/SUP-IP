/* СУП-ИП · единый установщик «всё в одном» для Windows x64 (v1.31.1).
 *
 * Это нативная оболочка установщика: она не содержит логики продукта, а распаковывает
 * встроенную поставку (сервер, веб-клиент, документация, наборы испытаний, средства
 * сборки и сценарий установки) и запускает сценарий настройки PowerShell.
 *
 * Формат файла: [PE-образ установщика][поставка][32-байтовый след]
 *   след: 16 байт сигнатуры "SUP-IP-FULL-01" + uint64 смещение поставки + uint64 размер
 *   поставка: последовательность записей
 *     uint16 длина имени (UTF-8, разделитель «/»), uint64 размер данных, имя, данные
 * Формат простой и проверяемый: tools/build_full_installer.py собирает файл и затем
 * сам его разбирает обратно, сверяя SHA-256 каждого файла.
 *
 * Использование:
 *    SUP-IP-Setup-full-Arena.exe                  — обычная установка (Program Files\SUP-IP)
 *    SUP-IP-Setup-full-Arena.exe /D=D:\SUP-IP     — установка в свой каталог
 *    SUP-IP-Setup-full-Arena.exe /S               — тихая установка (без вопросов)
 * Код возврата: 0 — успех, 2 — повреждён встроенный пакет, иное — код сценария настройки.
 */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define FOOTER_SIZE 32
static const char MAGIC[16] = { 'S','U','P','-','I','P','-','F','U','L','L','-','0','1','\0','\0' };

static void fail(const wchar_t *text) {
    MessageBoxW(NULL, text, L"СУП-ИП — установка", MB_ICONERROR | MB_OK);
    wprintf(L"ОШИБКА: %s\n", text);
}

static BOOL read_at(HANDLE h, unsigned long long off, void *buf, DWORD len) {
    LARGE_INTEGER li;
    li.QuadPart = (LONGLONG)off;
    if (!SetFilePointerEx(h, li, NULL, FILE_BEGIN)) return FALSE;
    DWORD done = 0;
    return ReadFile(h, buf, len, &done, NULL) && done == len;
}

static unsigned short rd16(const unsigned char *p) { return (unsigned short)(p[0] | (p[1] << 8)); }

static unsigned long long rd64(const unsigned char *p) {
    unsigned long long v = 0;
    for (int i = 7; i >= 0; --i) v = (v << 8) | p[i];
    return v;
}

/* Каталоги создаются по одному: CreateDirectoryW не создаёт вложенные пути. */
static BOOL ensure_dir(const wchar_t *path) {
    wchar_t buf[MAX_PATH * 2];
    if (wcslen(path) >= MAX_PATH * 2) return FALSE;
    wcscpy(buf, path);
    for (wchar_t *p = buf + 3; *p; ++p) {
        if (*p == L'\\' || *p == L'/') {
            wchar_t saved = *p;
            *p = L'\0';
            CreateDirectoryW(buf, NULL);
            *p = saved;
        }
    }
    return CreateDirectoryW(buf, NULL) || GetLastError() == ERROR_ALREADY_EXISTS;
}

static BOOL launch_setup(const wchar_t *root, BOOL silent) {
    wchar_t script[MAX_PATH * 2];
    _snwprintf(script, MAX_PATH * 2, L"%s\\installer\\setup_full.ps1", root);
    if (GetFileAttributesW(script) == INVALID_FILE_ATTRIBUTES) {
        fail(L"В поставке отсутствует installer\\setup_full.ps1 — пакет повреждён.");
        return FALSE;
    }
    wchar_t cmd[MAX_PATH * 6];
    _snwprintf(cmd, MAX_PATH * 6,
               L"powershell.exe -NoProfile -ExecutionPolicy Bypass -File \"%s\" -Root \"%s\"%s",
               script, root, silent ? L" -Silent" : L"");
    STARTUPINFOW si;
    PROCESS_INFORMATION pi;
    ZeroMemory(&si, sizeof(si));
    si.cb = sizeof(si);
    ZeroMemory(&pi, sizeof(pi));
    wprintf(L"Настройка: %s\n", cmd);
    if (!CreateProcessW(NULL, cmd, NULL, NULL, FALSE, 0, NULL, root, &si, &pi)) {
        fail(L"Не удалось запустить сценарий настройки (powershell.exe). "
             L"Проверьте, что PowerShell 5.1 доступен в системе.");
        return FALSE;
    }
    WaitForSingleObject(pi.hProcess, INFINITE);
    DWORD code = 0;
    GetExitCodeProcess(pi.hProcess, &code);
    CloseHandle(pi.hProcess);
    CloseHandle(pi.hThread);
    if (code != 0) {
        wchar_t msg[512];
        _snwprintf(msg, 512, L"Сценарий настройки завершился с кодом %lu. "
                             L"Журнал: %s\\data\\logs\\setup.log и %%TEMP%%\\SUP-IP-Setup.log",
                   (unsigned long)code, root);
        fail(msg);
    }
    return code == 0;
}

int wmain(int argc, wchar_t **argv) {
    wprintf(L"СУП-ИП · единый установщик «всё в одном» (СУП-ИП 1.31.1)\n");

    wchar_t root[MAX_PATH * 2];
    wchar_t self[MAX_PATH * 2];
    BOOL silent = FALSE;
    if (!GetEnvironmentVariableW(L"ProgramFiles", root, MAX_PATH)) wcscpy(root, L"C:\\Program Files");
    wcscat(root, L"\\SUP-IP");
    for (int i = 1; i < argc; ++i) {
        if (_wcsicmp(argv[i], L"/S") == 0 || _wcsicmp(argv[i], L"-S") == 0) silent = TRUE;
        else if (wcsncmp(argv[i], L"/D=", 3) == 0) wcscpy(root, argv[i] + 3);
    }
    if (!GetModuleFileNameW(NULL, self, MAX_PATH * 2)) { fail(L"Не удалось определить файл установщика."); return 2; }

    HANDLE h = CreateFileW(self, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, 0, NULL);
    if (h == INVALID_HANDLE_VALUE) { fail(L"Не удалось открыть файл установщика."); return 2; }

    LARGE_INTEGER fsize;
    if (!GetFileSizeEx(h, &fsize) || fsize.QuadPart < FOOTER_SIZE) {
        CloseHandle(h);
        fail(L"Файл установщика повреждён (нет встроенной поставки).");
        return 2;
    }
    unsigned char footer[FOOTER_SIZE];
    if (!read_at(h, (unsigned long long)fsize.QuadPart - FOOTER_SIZE, footer, FOOTER_SIZE) ||
        memcmp(footer, MAGIC, 16) != 0) {
        CloseHandle(h);
        fail(L"Сигнатура встроенной поставки не найдена — файл установщика повреждён.");
        return 2;
    }
    unsigned long long off = rd64(footer + 16);
    unsigned long long size = rd64(footer + 24);
    if (!size || off + size + FOOTER_SIZE != (unsigned long long)fsize.QuadPart) {
        CloseHandle(h);
        fail(L"Встроенная поставка имеет неверный размер — файл установщика повреждён.");
        return 2;
    }

    wprintf(L"Каталог установки: %s\nФайлов в поставке: распаковка…\n", root);
    if (!ensure_dir(root)) {
        CloseHandle(h);
        fail(L"Не удалось создать каталог установки. Запустите установщик от имени администратора.");
        return 2;
    }

    unsigned long long pos = off, end = off + size;
    int files = 0;
    while (pos + 10 <= end) {
        unsigned char head[10];
        if (!read_at(h, pos, head, 10)) { CloseHandle(h); fail(L"Ошибка чтения поставки."); return 2; }
        unsigned short nlen = rd16(head);
        unsigned long long dlen = rd64(head + 2);
        pos += 10;
        if (!nlen || nlen > 512 || pos + nlen + dlen > end) {
            CloseHandle(h);
            fail(L"Структура поставки повреждена (запись файла).");
            return 2;
        }
        char nameA[513];
        if (!read_at(h, pos, nameA, nlen)) { CloseHandle(h); fail(L"Ошибка чтения имени файла."); return 2; }
        nameA[nlen] = '\0';
        pos += nlen;
        wchar_t nameW[513];
        MultiByteToWideChar(CP_UTF8, 0, nameA, -1, nameW, 513);
        for (wchar_t *p = nameW; *p; ++p) if (*p == L'/') *p = L'\\';
        wchar_t full[MAX_PATH * 2];
        _snwprintf(full, MAX_PATH * 2, L"%s\\%s", root, nameW);
        for (wchar_t *p = full + wcslen(root) + 1; *p; ++p) if (*p == L'\\') { *p = L'\0'; ensure_dir(full); *p = L'\\'; }
        HANDLE out = CreateFileW(full, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
        if (out == INVALID_HANDLE_VALUE) {
            wchar_t msg[MAX_PATH * 2 + 128];
            _snwprintf(msg, MAX_PATH * 2 + 128, L"Не удалось записать файл: %s", full);
            CloseHandle(h);
            fail(msg);
            return 2;
        }
        unsigned long long left = dlen;
        char buf[65536];
        while (left) {
            DWORD chunk = (DWORD)(left > sizeof(buf) ? sizeof(buf) : left);
            if (!read_at(h, pos, buf, chunk)) { CloseHandle(out); CloseHandle(h); fail(L"Ошибка чтения данных файла."); return 2; }
            DWORD written = 0;
            if (!WriteFile(out, buf, chunk, &written, NULL) || written != chunk) {
                CloseHandle(out);
                CloseHandle(h);
                fail(L"Ошибка записи файла на диск (нет места или нет прав).");
                return 2;
            }
            pos += chunk;
            left -= chunk;
        }
        CloseHandle(out);
        files++;
    }
    CloseHandle(h);
    wprintf(L"Распаковано файлов: %d\n", files);
    if (!launch_setup(root, silent)) return 2;

    wchar_t done[MAX_PATH * 2 + 200];
    _snwprintf(done, MAX_PATH * 2 + 200,
               L"Установка завершена.\n\nКаталог: %s\nЖурнал установки: %s\\data\\logs\\setup.log\n\n"
               L"Запуск сервера: ярлык «СУП-ИП» в меню «Пуск» или run.bat в каталоге установки.",
               root, root);
    if (!silent) MessageBoxW(NULL, done, L"СУП-ИП — установка завершена", MB_ICONINFORMATION | MB_OK);
    wprintf(L"ГОТОВО: %s\n", root);
    return 0;
}
