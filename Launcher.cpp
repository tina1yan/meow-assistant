#include <windows.h>
#include <shellapi.h>
#include <string>
#include <vector>
#include <filesystem>
using namespace std;

static int problem(const wchar_t* msg, bool show) {
    if (show) MessageBoxW(nullptr,msg,L"喵喵小助手",MB_OK|MB_ICONERROR);
    return 110;
}

int WINAPI wWinMain(HINSTANCE,HINSTANCE,LPWSTR,int) {
    int count=0;
    auto args=CommandLineToArgvW(GetCommandLineW(),&count);
    if (!args) return 109;
    bool gui=count==1;
    vector<wchar_t> path(32768);
    if(!GetModuleFileNameW(nullptr,path.data(),(DWORD)path.size())) return 108;
    const auto folder=filesystem::path(path.data()).parent_path();
    const auto runtime=folder/L"runtime";
    const auto mainFile=folder/L"start.py";
    if(!SetDefaultDllDirectories(LOAD_LIBRARY_SEARCH_SYSTEM32|LOAD_LIBRARY_SEARCH_USER_DIRS|LOAD_LIBRARY_SEARCH_APPLICATION_DIR) ||
       !AddDllDirectory(runtime.c_str()) ||
       !SetCurrentDirectoryW(folder.c_str()) ||
       GetFileAttributesW(mainFile.c_str())==INVALID_FILE_ATTRIBUTES)
        return problem(L"本机程序文件不完整，请重新安装喵喵小助手。",gui);
    HANDLE active=CreateMutexW(nullptr,FALSE,L"Local\\MeowAssistant.Running.5EA8266D");
    auto lib=LoadLibraryExW((runtime/L"python312.dll").c_str(),nullptr,
                            LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR|LOAD_LIBRARY_SEARCH_DEFAULT_DIRS);
    using Main=int(__cdecl*)(int,wchar_t**);
    auto entry=lib ? reinterpret_cast<Main>(GetProcAddress(lib,"Py_Main")) : nullptr;
    if(!entry) return problem(L"无法加载随软件安装的运行环境，请重新安装喵喵小助手。",gui);
    vector<wstring> cli={path.data(),L"-I",L"-B",L"-X",L"utf8",mainFile.wstring()};
    for(int i=1;i<count;i++) cli.emplace_back(args[i]);
    LocalFree(args);
    vector<wchar_t*> raw;
    for(auto& item:cli) raw.push_back(item.data());
    raw.push_back(nullptr);
    const int rc=entry((int)cli.size(),raw.data());
    if(active) CloseHandle(active);
    if(gui && rc!=0 && rc!=71)
        return problem(L"启动失败。请检查数据目录是否可写，或重新安装软件。",true);
    return rc;
}
