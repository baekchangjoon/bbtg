package com.example.settle.mapper;

import java.math.BigDecimal;
import org.apache.ibatis.annotations.Mapper;

@Mapper
public interface PartnerMapper {
    BigDecimal findFeeRate(String partnerId);
}
