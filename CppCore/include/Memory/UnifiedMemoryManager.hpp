#pragma once
#include <stdio.h>

namespace Memory {

    class UnifiedMemoryManager {
    public:
        explicit UnifiedMemoryManager(size_t totalBytes);

        bool RequestStorage(size_t bytes);
        bool RequestExecution(size_t bytes);

        void ReleaseStorage(size_t bytes);
        void ReleaseExecution(size_t bytes);

        size_t GetStorageUsage() const;
        size_t GetExecutionUsage() const;

    private:
        size_t m_totalBytes;
        size_t m_storageLimit;
        size_t m_executionLimit;

        size_t m_storageUsed;
        size_t m_executionUsed;
    };

}