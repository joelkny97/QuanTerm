#pragma once
#include <vector>
#include <cstdint>

namespace Memory
{
    class ColumnarBlock {
    public:
        explicit ColumnarBlock(size_t capacity);

        void append(double price, double volume, int64_t timestamp);
        bool isFull() const;
        size_t size() const;
        size_t capacity() const;

        const std::vector<double>& getPrices() const;
        const std::vector<double>& getVolumes() const;
        const std::vector<int64_t>& getTimestamps() const;

        size_t getMemoryUsage() const;

    private:
        size_t m_capacity;
        size_t m_size;

        std::vector<double> m_prices;
        std::vector<double> m_volumes;
        std::vector<int64_t> m_timestamps;
    };
    
} // namespace Memory


