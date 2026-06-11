#include "Memory/ColumnarBlock.hpp"

ColumnarBlock::ColumnarBlock(size_t capacity)
    : capacity_(capacity), size_(0)
{
    prices_.reserve(capacity);
    volumes_.reserve(capacity);
    timestamps_.reserve(capacity);
}

void ColumnarBlock::append(double price, double volume, int64_t timestamp) {
    if (is_full()) return;

    prices_.push_back(price);
    volumes_.push_back(volume);
    timestamps_.push_back(timestamp);
    size_++;
}

bool ColumnarBlock::is_full() const {
    return size_ >= capacity_;
}

size_t ColumnarBlock::size() const {
    return size_;
}

const std::vector<double>& ColumnarBlock::prices() const {
    return prices_;
}

const std::vector<double>& ColumnarBlock::volumes() const {
    return volumes_;
}

const std::vector<int64_t>& ColumnarBlock::timestamps() const {
    return timestamps_;
}

size_t ColumnarBlock::memory_usage() const {
    return prices_.capacity() * sizeof(double) +
           volumes_.capacity() * sizeof(double) +
           timestamps_.capacity() * sizeof(int64_t);
}