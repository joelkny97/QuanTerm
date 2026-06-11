#include "Memory/ColumnarBlock.hpp"
#include "Memory/UnifiedMemoryManager.hpp"
#include "Data/IMarketDataRepository.hpp"
#include <stdio.h>
#include <cstdint>


namespace Data {

class InMemoryMarketDataRepository : public IMarketDataRepository {
public:
    explicit InMemoryMarketDataRepository(
        std::shared_ptr<Memory::UnifiedMemoryManager> memoryManager,
        size_t blockCapacity) : IMarketDataRepository() {};


    void appendTick(
        const std::string& symbol,
        double price,
        double volume,
        int64_t timestamp) override;

    const std::vector<
        std::shared_ptr<Memory::ColumnarBlock>>&
    getBlocks(const std::string& symbol) const override;

private:
    std::shared_ptr<Memory::UnifiedMemoryManager> m_memoryManager;
    size_t m_blockCapacity;

    std::unordered_map<
        std::string,
        std::vector<std::shared_ptr<Memory::ColumnarBlock>>
    > m_symbolBlocks;
};

} // namespace Data