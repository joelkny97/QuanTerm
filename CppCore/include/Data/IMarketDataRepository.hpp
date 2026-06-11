#pragma once
#include <stdio.h>
#include <cstdint>
#include <vector>
#include "Memory/ColumnarBlock.hpp"

namespace Data {

class IMarketDataRepository {
public:
    virtual ~IMarketDataRepository() = default;

    virtual void appendTick(
        const std::string& symbol,
        double price,
        double volume,
        int64_t timestamp) = 0;

    virtual const std::vector<
        std::shared_ptr<Memory::ColumnarBlock>>&
    getBlocks(const std::string& symbol) const = 0;
};

} // namespace Data